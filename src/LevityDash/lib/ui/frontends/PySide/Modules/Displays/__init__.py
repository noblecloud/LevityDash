from typing import TYPE_CHECKING

from PySide6.QtGui import QPainterPath, QPainter
from PySide6.QtWidgets import QGraphicsItemGroup, QStyleOptionGraphicsItem, QWidget


class Surface(QGraphicsItemGroup):
	if TYPE_CHECKING:
		from ... import LevityScene
		from ..Panel import Panel
		def scene(self) -> LevityScene: ...

		def parentItem(self) -> Panel: ...

	def __init__(self, parent: 'Panel'):
		QGraphicsItemGroup.__init__(self)
		self.setParentItem(parent)

	def boundingRect(self):
		return self.parentItem().rect()

	def boundingRegion(self, itemToDeviceTransform):
		return self.parentItem().boundingRegion(itemToDeviceTransform)

	def shape(self) -> QPainterPath:
		return self.parentItem().shape()

	def _debug_paint(self, painter: QPainter, option: QStyleOptionGraphicsItem, widget: QWidget):
		self._normal_paint(painter, option, widget)
		addRect(painter, self.boundingRect(), color=self._debug_paint_color, offset=1)


class SurfaceCentered(Surface):

	def shape(self) -> QPainterPath:
		return self.parentItem().shape().translated(self.parentItem().rect().center())

	def boundingRect(self):
		return self.parentItem().rect().translated(-self.parentItem().rect().center())

	def boundingRegion(self, itemToDeviceTransform):
		return self.parentItem().boundingRegion(itemToDeviceTransform).translated(self.parentItem().rect().center())


from .Text import *
from .Label import *
from .Annotations import *
from .DateTime import *
from .Gauge import *
from .Realtime import Realtime
from .Moon import Moon
from .Marks import Marks
from .retro.item import Retro
from .Graph import *
from .polar.item import Polar
from .weathermap.item import WeatherMap
from .image.item import Image
from .zoneplot.item import ZonePlot
from .timeline.item import Timeline
from .ambient.item import Ambient
from .heatmap.item import Heatmap
from .flow.item import Flow
