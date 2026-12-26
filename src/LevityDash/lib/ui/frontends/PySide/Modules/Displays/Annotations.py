import re
from PySide6.QtCore import QRectF, QPointF, QPoint
from PySide6.QtGui import QBrush
from abc import abstractmethod
from datetime import datetime
from numbers import Number
from typing import Any, TypeVar, ClassVar, Type, Callable, Dict, Optional

from LevityDash.lib.stateful import Stateful, StateProperty, DefaultGroup
from LevityDash.lib.stateful_mixins import ColorGradientMixin
from LevityDash.lib.ui import UILogger, Color
from LevityDash.lib.ui.fonts import FontWeight
from LevityDash.lib.ui.Groups import SizeGroup
from LevityDash.lib.ui.Geometry import Size, DisplayPosition, Alignment, AlignmentFlag, Dimension, getDPI, LineWeight
from LevityDash.lib.ui.frontends.PySide.Modules.Displays import Text, Surface
from LevityDash.lib.ui.frontends.PySide.utils import SoftShadow, ViewScale
from LevityDash.lib.utils import numberRegex, Unset, Axis
from LevityDash.lib.utils.protocols import GraphItem, HasWeight
from unitcorn import Length, Percentage, Measurement
from unitcorn.length import Centimeter, Millimeter, Inch

log = UILogger.getChild('Annotations')



#: (unit class, raw value) -> inches. `Length.inch` builds two or three unit objects per call and
#: `textSize_px` runs for every annotation on every layout pass (~11k calls per 20 s on the station
#: dashboard), while the label heights in use are a handful of fixed values.
_inchesCache: dict = {}


def _inches(length: Length) -> float:
	key = (type(length), float(length))
	try:
		return _inchesCache[key]
	except KeyError:
		if len(_inchesCache) > 512:
			_inchesCache.clear()
		return _inchesCache.setdefault(key, float(length.inch))

class AnnotationText(Text):
	textSize: Length | Size.Height
	shadow = SoftShadow
	labelGroup: 'AnnotationLabels'
	value: Any
	timestamp: datetime
	scaleToFit: bool = True

	# Section Annotation Text
	def __init__(self, labelGroup: 'AnnotationLabels' = None, **kwargs):
		if labelGroup is None:
			raise TypeError('labelGroup must be passed as a keyword argument')
		self.labelGroup = labelGroup
		if (scaleToFit := kwargs.pop('scaleToFit', None)) is not None:
			self.scaleToFit = scaleToFit
		try:
			super(AnnotationText, self).__init__(parent=labelGroup.surface, **kwargs)
		except TypeError as e:
			raise AttributeError(f'Error initializing {self.__class__.__name__}: {e}')

	# self.setCacheMode(QGraphicsItem.ItemCoordinateCache)

	def setZValue(self, z: float) -> None:
		z = max(i.graphic.zValue() for i in self.figure.plots) + 10
		super(Text, self).setZValue(z)

	@property
	def value(self):
		return self._value

	@value.setter
	def value(self, value):
		self._value = value
		self.refresh()

	@property
	def surface(self):
		return self.labelGroup.surface

	@property
	def allowedWidth(self):
		return 400

	def getTextPosition(self, limitRect: QRectF = None) -> QPointF:
		return QPoint(0, 0)

	def scaleSelection(self, x, y):
		if self.scaleToFit:
			if y * self._sizeHintRect.width() > self.allowedWidth and y > x:
				return x
		return y

	@property
	def limitRect(self) -> QRectF:
		try:
			viewScale = self.scene().viewScale
		except AttributeError:
			viewScale = ViewScale(1, 1)
		rect = QRectF(0, 0, self.allowedWidth / viewScale.x, self.labelGroup.textSize_px / viewScale.y)
		rect.moveCenter(QPointF(0, 0))
		return rect

	@property
	def height_limit(self):
		return self.limitRect.height()

	@property
	def displayPosition(self) -> DisplayPosition:
		return self.labelGroup.position

	@property
	def containingRect(self) -> QRectF:
		return self.surface.rect()

	@property
	def offset(self) -> float:
		return self.labelGroup.offset_px

	@property
	def x(self) -> float:
		return self.pos().x()

	@property
	def y(self) -> float:
		return self.pos().y()

	@property
	def position(self) -> QPointF:
		return QPointF(self.x, self.y)

	@position.setter
	def position(self, value):
		self.setPos(value)

	def delete(self):
		if scene := self.scene():
			scene.removeItem(self)
		if (group := getattr(self, '_sized', None)) is not None:
			group.removeItem(self)
		if (pool := self.action_pool) is not None:
			if pool.instance is self:
				pool.delete()
			return
		if groupRemove := getattr(self.labelGroup, 'removeItem', None) is not None:
			groupRemove(self)
			return


AnnotationTextVar = TypeVar('AnnotationTextVar', bound=AnnotationText)


class AnnotationLabels(list[AnnotationTextVar], Stateful, ColorGradientMixin, tag=...):
	__typeCache__: ClassVar[dict[Type[AnnotationTextVar], Type[list[AnnotationTextVar]]]] = {}
	__labelClass: ClassVar[Type[AnnotationTextVar]] = AnnotationText

	source: Any
	surface: Surface

	enabled: bool
	position: DisplayPosition
	labelHeight: Length | Size.Height
	offset: Length | Size.Height

	_enabled: bool

	def __class_getitem__(cls, item: Type[AnnotationText]):
		if not issubclass(item, AnnotationText):
			raise TypeError('item must be a subclass of PlotLabels')
		if item not in cls.__typeCache__:
			cls.__typeCache__[item] = type(f'{item.__name__}Labels', (cls,), {'__labelClass': item})
		return cls.__typeCache__[item]

	def pre_init(self, source, surface, **kwargs) -> dict:
		self.source = source
		self.surface = surface
		self.add_defaults_to_state(kwargs)
		return kwargs

	def __init__(self, source: Any, surface: Surface, *args, **kwargs):
		self.prep_init(args=args, kwargs=kwargs)
		kwargs = self.pre_init(source, surface, **kwargs)
		super(AnnotationLabels, self).__init__()
		self.post_init(**kwargs)
		self.setItemState(kwargs)

	def post_init(self, **state: dict):
		pass

	# ======= abstract methods ======== #
	@abstractmethod
	def refresh(self):
		...

	@abstractmethod
	def onDataChange(self, axis: Axis):
		...

	""" Called when the data of the axis changes. """

	@abstractmethod
	def onAxisTransform(self, axis: Axis):
		...

	""" 
	Called when the axis transform changes.
	For example, when the graph timeframe window changes. 
	"""

	@abstractmethod
	def labelFactory(self, **kwargs) -> 'AnnotationText':
		...

	""" Creates labels for the data."""

	# ======= size group ======== #
	@property
	def groupOwner(self):
		"""The panel whose scopes (`local.`, `parent.`, `name@panel`) `matchingGroup` resolves against."""
		return self.surface

	def dress(self, label: AnnotationTextVar) -> None:
		"""Give a label the group's own `font` and `weight`; unset, it keeps the default face."""
		if self.font is not None:
			label.setFontFamily(self.font, update=False)
		if self.weight is not None:
			label.setFontWeight(FontWeight[self.weight].Qt6Weight)

	def append(self, label: AnnotationTextVar):
		super().append(label)
		self.dress(label)
		if (group := self.matchingGroup) is not None:
			group.addItem(label)

	def extend(self, labels):
		labels = list(labels)
		super().extend(labels)
		for label in labels:
			self.dress(label)
		if (group := self.matchingGroup) is not None:
			for label in labels:
				group.addItem(label)

	# ======= shared methods ======== #
	def resize(self, newSize: int):
		currentSize = len(self)
		if newSize > currentSize:
			self.extend([self.labelFactory() for _ in range(newSize - currentSize)])
		elif newSize < currentSize:
			for _ in range(currentSize - newSize):
				self.pop().delete()

	def parseSize(self, value: str | float | int, default) -> Length | Size.Height | Size.Width:
		match value:
			case str(value):
				unit = ''.join(re.findall(r'[^\d\.\,\-\+]+', value)).strip(' ')
				match unit:
					case 'cm':
						value = Centimeter(float(value.strip(unit)))
						value.precision = 3
						value.max = 10
						return value
					case 'mm':
						value = Millimeter(float(value.strip(unit)))
						value.precision = 3
						value.max = 10
						return value
					case 'in':
						value = Inch(float(value.strip(unit)))
						value.precision = 3
						value.max = 10
						return value
					case 'pt' | 'px':
						return Size.Height(float(value.strip(unit)), absolute=True)
					case '%':
						return Size.Height(float(value.strip(unit)) / 100, relative=True)
					case 'lw':
						match self.source:
							case GraphItem(graphic=HasWeight(weight_px=_)):
								value = float(value.strip(unit))
								return LineWeight(value, relative=True)
							case _:
								return value
					case _:
						try:
							return Centimeter(float(value))
						except Exception as e:
							log.error(e)
							return Centimeter(1)
			case float(value) | int(value):
				return Centimeter(float(value))
			case _:
				log.error(f'{value} is not a valid value for labelHeight.  Using default value of 1cm for now.')
				return default

	# Section .properties
	# ======= state properties ======== #

	# ----------- enabled ------------- #
	@StateProperty(default=True, allowNone=False, singleVal=True, after=refresh)
	def enabled(self) -> bool:
		return getattr(self, '_enabled', True)

	@enabled.setter
	def enabled(self, value):
		self._enabled = value

	# ----------- font ------------- #
	@StateProperty(default=None, allowNone=True)
	def font(self) -> Optional[str]:
		"""The font family of these labels, or a theme font token such as `$display`. Unset, the app's default font."""
		return getattr(self, '_font', None)

	@font.setter
	def font(self, value: Optional[str]):
		self._font = value
		for label in self:
			self.dress(label)

	@StateProperty(default=None, allowNone=True)
	def weight(self) -> Optional[str]:
		"""The font weight of these labels, such as `SemiBold`. Unset, the default font's own."""
		return getattr(self, '_weight', None)

	@weight.setter
	def weight(self, value: Optional[str]):
		self._weight = value
		for label in self:
			self.dress(label)

	# ----------- matchingGroup ------------- #
	@StateProperty(default=None, after=refresh)
	def matchingGroup(self) -> Optional[SizeGroup]:
		"""Size group every label here joins, so their text matches the group's other members."""
		return getattr(self, '_matchingGroup', None)

	@matchingGroup.setter
	def matchingGroup(self, value: Optional[SizeGroup]):
		current = getattr(self, '_matchingGroup', None)
		if current is not None and current is not value:
			for label in self:
				current.removeItem(label)
		self._matchingGroup = value
		if value is not None:
			for label in self:
				value.addItem(label)

	@matchingGroup.decode
	def matchingGroup(self, value: str | dict | None) -> Optional[SizeGroup]:
		if value is None:
			return None
		if isinstance(value, str):
			value = {'group': value}
		return self.groupOwner.getAttrGroup(**value)

	@matchingGroup.encode
	def matchingGroup(self, value: Optional[SizeGroup]) -> str | dict | None:
		# A group is saved the way it was written; the scope is not recoverable from the group alone.
		return (getattr(self, '_rawItemState', None) or {}).get('matchingGroup')

	# ----------- format ------------- #
	@StateProperty(key='format', default=None, allowNone=False)
	def format_spec(self) -> str | dict:
		return getattr(self, '_format_spec', None)

	@format_spec.setter
	def format_spec(self, value: str | dict):
		self._format_spec = value

	def format_value(self, value: Measurement) -> str:
		format_spec = self.format_spec
		if format_spec is not None:
			if isinstance(value, Measurement):
				match format_spec:
					case str():
						return value.__format__(format_spec)
					case dict():
						return value.__format__('', **format_spec)
		elif value is None:
			return "⋯"
		return str(value)

	# ----------- opacity ------------- #
	@StateProperty(default=DefaultGroup('100%', 1.0), allowNone=False, after=refresh)
	def opacity(self) -> float:
		return self._opacity

	@opacity.setter
	def opacity(self, value: float):
		if getattr(self, '_opacity', 1) != value:
			list(map(lambda x: x.setOpacity(value), self))
		self._opacity = value

	@opacity.decode
	def opacity(value: int | str) -> float:
		if isinstance(value, str):
			number = float((numberRegex.search(value) or {'number': 1})['number'])
			if '%' in value:
				value = (number or 100) / 100
				value = sorted((value, 0, 1))[1]
			else:
				value = number
		if value > 100:
			value /= 255
		if value >= 100:
			value /= 100
		value = sorted((0, value, 1))[1]
		return value

	@opacity.encode
	def opacity(value: float) -> str:
		return f'{value * 100:.4g}%'

	@property
	@abstractmethod
	def values(self) -> list[Number]:
		raise NotImplementedError('Subclasses must implement values')

	@property
	def fill_brush(self) -> Dict[Number, QBrush]:
		values = self.values
		if (gradient := self.gradient) is not None:
			return {value: QBrush(gradient.get_color_for_value(value).QColor) for value in values}
		return {value: QBrush(self.color.QColor) for value in values}

	def _set_fill_brush(self, brushes: Dict[Number, QBrush]):
		for label in self:
			label.setBrush(brushes[label.value])

	def get_label_color(self, label: AnnotationText) -> Color:
		if (gradient := self.gradient) is not None:
			return gradient.get_color_for_value(label.value)
		return self.color

	# ---------- position ------------ #
	@StateProperty(default=DisplayPosition.Auto, allowNone=False, singleVal=True)
	def position(self) -> DisplayPosition:
		return getattr(self, '_position', Unset) or type(self).position.default(type(self))

	@position.setter
	def position(self, value: DisplayPosition):
		self._position = value

	@position.decode
	def position(self, value: str) -> DisplayPosition:
		return DisplayPosition[value]

	# ----------- height ------------- #
	@StateProperty(key='height', default=Centimeter(0.5), allowNone=False, after=refresh)
	def labelHeight(self) -> Length | Size.Height:
		value = getattr(self, '_labelHeight', Unset) or type(self).labelHeight.default(type(self))
		return value

	@labelHeight.setter
	def labelHeight(self, value: Length | Size.Height):
		self._labelHeight = value

	@labelHeight.decode
	def labelHeight(self, value: str | float | int) -> Length | Size.Height:
		return self.parseSize(value, type(self).labelHeight.default(type(self)))

	@labelHeight.encode
	def labelHeight(self, value: Length | Size.Height) -> str:
		if isinstance(value, Length) or hasattr(value, 'precision'):
			return f'{value:.3f}'
		return value

	# ----------- offset ------------- #m
	@StateProperty(default=Size.Height(5, absolute=True), allowNone=False, after=refresh)
	def offset(self) -> Length | Size.Height | Percentage:
		if (offset := getattr(self, '_offset', Unset)) is not Unset:
			return offset
		return type(self).offset.default(type(self))

	@offset.setter
	def offset(self, value: Length | Size.Height | Percentage):
		self._offset = value

	@offset.decode
	def offset(self, value: str | float | int) -> Length | Size.Height:
		return self.parseSize(value, type(self).offset.default(type(self)))

	@offset.encode
	def offset(self, value: Length | Size.Height) -> str:
		if isinstance(value, Length) or hasattr(value, 'precision'):
			return f'{value:.3f}'
		return value

	# --------- alignment ------------ #
	@StateProperty(default=None, allowNone=True)
	def alignment(self) -> Alignment | None:
		return getattr(self, '_alignment', Unset) or type(self).alignment.default(type(self)) or self.alignmentAuto

	@alignment.setter
	def alignment(self, value: Alignment | None):
		self._alignment = value

	@alignment.decode
	def alignment(value: str | int | tuple[AlignmentFlag, AlignmentFlag] | AlignmentFlag) -> Alignment:
		if isinstance(value, (str, int)):
			alignment = AlignmentFlag[value]
		elif value is None:
			alignment = AlignmentFlag.Center
		elif isinstance(value, tuple):
			return Alignment(*value)
		else:
			alignment = AlignmentFlag.Center
		return Alignment(alignment)

	@alignment.condition
	def alignment(self, value: Alignment | None) -> bool:
		return value is not None and value != self.alignmentAuto

	# ======= label properties ======= #
	@property
	def textSize_px(self) -> float:
		textHeight = self.labelHeight
		if isinstance(textHeight, Dimension):
			if textHeight.absolute:
				textHeight = float(textHeight)
			else:
				textHeight = float(textHeight.toAbsolute(self.text_size_relative_to))
		elif isinstance(textHeight, Length):
			# A physical length needs a screen to resolve against, but during a
			# dashboard reload the outgoing items are detached from the scene
			# before their timers stop, so `scene()` is None and this raised
			# "'NoneType' object has no attribute 'view'". It fired ~180 times
			# per switch, and since it aborts text scaling every *text* item -
			# titles, value-stack labels, the hero - came back unsized and
			# invisible while gauges and graphs survived. `getDPI(None)`
			# already resolves a sensible screen, so ask for that instead.
			# `limitRect` above guards the same shape.
			scene = self.surface.scene() if self.surface is not None else None
			view = getattr(scene, 'view', None)
			dpi = getDPI(view.screen() if view is not None else None)
			# dpi = 1080 / Centimeter(13.5).inch
			textHeight = _inches(textHeight) * dpi
		return textHeight

	@property
	def text_size_relative_to(self) -> Length | Size.Height | float:
		return self.surface.boundingRect().height()

	@property
	def offset_px(self) -> float:
		offset = self.offset
		match offset, self.source:
			case LineWeight(), GraphItem(graphic=HasWeight(weight_px=_) as p):
				offset = offset.toAbsoluteF(p.weight_px)
			case Dimension(absolute=True), _:
				offset = float(offset)
			case Dimension(relative=True), _:
				offset = float(offset.toAbsolute(self.offset_relative_to))
			case Length(), _:
				dpi = getDPI(self.surface.scene().view.screen())
				offset = float(offset.inch) * dpi
			case Percentage(), _:
				offset = float(offset) * self.offset_relative_to
			case _, _:
				offset = float(offset)
		return offset

	@property
	def offset_relative_to(self) -> Length | Dimension:
		return self.surface.boundingRect().height()

	@property
	def alignmentAuto(self) -> Alignment:
		match self.position:
			case DisplayPosition.Top:
				return Alignment(AlignmentFlag.TopCenter)
			case DisplayPosition.Bottom:
				return Alignment(AlignmentFlag.BottomCenter)
			case DisplayPosition.Left:
				return Alignment(AlignmentFlag.CenterRight)
			case DisplayPosition.Right:
				return Alignment(AlignmentFlag.CenterLeft)
			case DisplayPosition.Center | DisplayPosition.Auto:
				return Alignment(AlignmentFlag.Center)
