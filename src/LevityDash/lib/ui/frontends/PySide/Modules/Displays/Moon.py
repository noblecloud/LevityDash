import math
from datetime import datetime, timedelta, timezone
from dataclasses import replace
from functools import cached_property
from typing import Iterable, Tuple, TYPE_CHECKING

import numpy as np
from pylunar import MoonInfo as _MoonInfo
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPainterPath, QPen, QTransform
from PySide6.QtWidgets import QGraphicsPathItem, QGraphicsItem, QGraphicsDropShadowEffect
from ephem import previous_new_moon, next_new_moon

from LevityDash.lib.ui.colors import Color, theme
from LevityDash.lib.ui.frontends.PySide.utils import colorPalette
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.ui.Geometry import Alignment, AlignmentFlag
from LevityDash.lib import facing as facingLib, moonrealistic, skymap
from LevityDash.lib.moonorientation import brightLimbFromZenith, moonPhaseAngle, moonPosition
from LevityDash.lib.utils.shared import now
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.config import userConfig
from LevityDash.lib.ui import UILogger
from unitcorn import Angle, Time, Percentage

log = UILogger.getChild('Moon')

__all__ = ["Moon"]


class MoonInfo(_MoonInfo):
	"""
	Class to provide fractional age until pull request for pylunar is accepted and merged
	"""

	def fractional_age(self) -> float:
		prev_new = previous_new_moon(self.observer.date)
		next_new = next_new_moon(self.observer.date)
		return (self.observer.date - prev_new)/(next_new - prev_new)


class ThreeDimensionalPoint:
	__slots__ = ["x", "y", "z"]

	def __init__(self, x: float, y: float, z: float):
		self.x = x
		self.y = y
		self.z = z

	def __repr__(self):
		return f'<ThreeDimensionalPoint> x: {self.x}, y: {self.y}, z: {self.z}'

	def __add__(self, other: "ThreeDimensionalPoint") -> "ThreeDimensionalPoint":
		return ThreeDimensionalPoint(self.x + other.x, self.y + other.y, self.z + other.z)

	def __sub__(self, other: "ThreeDimensionalPoint") -> "ThreeDimensionalPoint":
		return ThreeDimensionalPoint(self.x - other.x, self.y - other.y, self.z - other.z)

	def __mul__(self, other: float) -> "ThreeDimensionalPoint":
		return ThreeDimensionalPoint(self.x*other, self.y*other, self.z*other)

	def __truediv__(self, other: float) -> "ThreeDimensionalPoint":
		return ThreeDimensionalPoint(self.x/other, self.y/other, self.z/other)

	def toQPointF(self) -> QPointF:
		return QPointF(self.x, self.y)

	def multipliedQPointF(self, other: float) -> QPointF:
		return QPointF(self.x*other, self.y*other)


class MoonBack(QGraphicsPathItem):
	if TYPE_CHECKING:
		def parentItem(self) -> 'Moon':
			...

	def __init__(self, parent: 'Moon'):
		super().__init__()
		self.setParentItem(parent)
		self.setAcceptHoverEvents(False)
		self.setAcceptedMouseButtons(Qt.NoButton)
		self.setPen(QPen(Qt.NoPen))
		self.setBrush(QBrush(Color.role('moon-shade').QColor))
		self.setZValue(-1)
		self.draw()

	def draw(self):
		bounds = self.parentItem().marginRect
		path = QPainterPath()
		radius = min(bounds.width(), bounds.height())/2
		path.addEllipse(QPointF(0, 0), radius, radius)
		self.setPath(path)

	def paint(self, painter: QPainter, option, widget):
		tW = painter.worldTransform()
		painter.setRenderHint(QPainter.Antialiasing)
		scale = min(tW.m11(), tW.m22())
		tW.scale(1/tW.m11(), 1/tW.m22())
		tW.scale(scale, scale)
		painter.setWorldTransform(tW, False)
		super().paint(painter, option, widget)


class MoonFront(QGraphicsPathItem):
	if TYPE_CHECKING:
		def parentItem(self) -> 'Moon':
			...

	def __init__(self, parent: 'Moon'):
		super().__init__()
		self.setParentItem(parent)
		self.setAcceptHoverEvents(False)
		self.setAcceptedMouseButtons(Qt.NoButton)
		self.setPen(QPen(Qt.NoPen))
		self.setBrush(Color.role('moon').QColor)
		self.setZValue(1)
		self.draw()

	def sphericalToCartesian(self, ascension: float, declination: float) -> ThreeDimensionalPoint:
		ascension += 90
		ascension = np.deg2rad(ascension)
		declination = np.deg2rad(declination)
		return ThreeDimensionalPoint(x=float(np.sin(ascension)*np.sin(declination)), y=float(np.cos(declination)), z=float(np.cos(ascension)*np.sin(declination)))

	def sphericalToCartesianArray(self, ascension: float, declination: Iterable) -> ThreeDimensionalPoint:
		values = np.array(list(declination))
		values = np.deg2rad(values)
		ascension = np.deg2rad(ascension + 90)
		x = np.sin(ascension)*np.sin(values)
		y = np.cos(values)
		# z = np.cos(ascension) * np.sin(values)
		return np.array([x, y]).T

	@property
	def pathPoints(self):
		## Todo: try to rewrite this to use an ellipse/curve rather than 240 lines
		phase = self.parentItem().phase
		r1 = range(0, 180, 3)
		r2 = range(180, 360, 3)
		if phase < 180:
			p1 = self.sphericalToCartesianArray(phase, r1)
			p2 = self.sphericalToCartesianArray(180, r2)
		else:
			p1 = self.sphericalToCartesianArray(180, r1)
			p2 = self.sphericalToCartesianArray(phase, r2)

		points = np.concatenate((p1, p2), axis=0)

		return points

	@staticmethod
	def litPath(phase: float, radius: float) -> QPainterPath:
		"""The lit part of the disc, before the sky rotation, as two exact arcs.

		A limb half-circle (right side when waxing, left when waning) and the terminator, a half-ellipse whose width
		is `cos(phase)` of the radius. The two meet at the poles, (0, -r) and (0, r), as true cusps, so a crescent's
		tips are sharp in any renderer; the old 120 sampled sphere points were an approximation of this and left a
		sliver along the tips that the canvas renderer stroked as a hairline.
		"""
		phase %= 360
		waxing = phase < 180
		width = radius*math.cos(math.radians(phase))*(1 if waxing else -1)  # signed x of the terminator's far point
		path = QPainterPath()
		circle = QRectF(-radius, -radius, 2*radius, 2*radius)
		path.moveTo(0, -radius)
		path.arcTo(circle, 90, -180 if waxing else 180)  # the limb, top to bottom
		half = abs(width)
		if half < 1e-9:
			path.closeSubpath()
			return path
		ellipse = QRectF(-half, -radius, 2*half, 2*radius)
		# the terminator, bottom to top, bulging to the side the sign of `width` says
		path.arcTo(ellipse, 270, 180 if width > 0 else -180)
		path.closeSubpath()
		return path

	def draw(self):
		path = self.litPath(self.parentItem().phase, self.parentItem().radius)
		t = QTransform()
		t.rotate(self.parentItem().getAngle())
		path = t.map(path)
		self.setPath(path)
		self.setTransformOriginPoint(self.parentItem().rect().center())

	TAPER_SLICES = 12
	#: Pixels of lit width below which Canvas Painter's fill shows the same ~2.4 px line whatever the real width
	#: (measured: column sums of a crescent's horn, QPainter against canvas); it matches QPainter from about 2 px.
	FRINGE_WIDTH = 2.2

	def taperedPieces(self, scale: float) -> list[tuple[QPainterPath, float]] | None:
		"""The lit shape as a body plus the two horns cut into slices, each with the opacity its width in pixels earns.

		For the renderers whose fill never goes thinner than one pixel (`painter.thinFillFringe`): a crescent's horn
		is a wedge that narrows to nothing, and drawn whole it ends in a hairline as wide as the pixel fringe. The body
		stops where the lit width reaches `FRINGE_WIDTH` device pixels; beyond it each slice is drawn at the opacity of its width over that, which comes close to the coverage QPainter gives it. None when the shape is nowhere thinner than a pixel.
		"""
		moon = self.parentItem()
		radius, phase = moon.radius, moon.phase%360
		c = math.cos(math.radians(phase))
		sigma = 1 if phase < 180 else -1
		reach = scale*radius*(1 - c)  # lit width in pixels is reach*sin(d), d the angle from a pole
		if radius <= 0 or reach <= self.FRINGE_WIDTH:
			return None
		d0 = math.degrees(math.asin(self.FRINGE_WIDTH/reach))
		if scale*radius*math.radians(d0) < 3:  # a horn only a few pixels long (a half or gibbous Moon): nothing to taper
			return None
		tau = 1 if sigma*c > 0 else -1
		circle = QRectF(-radius, -radius, 2*radius, 2*radius)
		body = QPainterPath()
		body.arcMoveTo(circle, 90 - sigma*d0)
		body.arcTo(circle, 90 - sigma*d0, -sigma*(180 - 2*d0))
		half = abs(c)*radius
		if half > 1e-9:
			body.arcTo(QRectF(-half, -radius, 2*half, 2*radius), 90 - tau*(180 - d0), tau*(180 - 2*d0))
		body.closeSubpath()

		def at(d: float, top: bool) -> tuple[QPointF, QPointF]:
			y = -radius*math.cos(math.radians(d))
			s = math.sin(math.radians(d))
			return QPointF(sigma*radius*s, y), QPointF(sigma*c*radius*s, y)

		pieces = [(body, 1.0)]
		for top in (True, False):
			for i in range(self.TAPER_SLICES):
				a, b = (d0*i/self.TAPER_SLICES), (d0*(i + 1)/self.TAPER_SLICES)
				if not top:
					a, b = 180 - a, 180 - b
				(la, ta), (lb, tb) = at(a, top), at(b, top)
				quad = QPainterPath(la)
				for point in (lb, tb, ta):
					quad.lineTo(point)
				quad.closeSubpath()
				pieces.append((quad, min(1.0, reach*math.sin(math.radians((a + b)/2))/self.FRINGE_WIDTH)))
		t = QTransform()
		t.rotate(moon.getAngle())
		return [(t.map(path), opacity) for path, opacity in pieces]

	def paint(self, painter, option, widget):
		tW = painter.worldTransform()
		painter.setRenderHint(QPainter.Antialiasing)
		scale = min(tW.m11(), tW.m22())
		tW.scale(1/tW.m11(), 1/tW.m22())
		tW.scale(scale, scale)
		painter.setWorldTransform(tW, False)
		if getattr(painter, 'thinFillFringe', False) and (pieces := self.taperedPieces(scale)):
			painter.setPen(Qt.NoPen)
			painter.setBrush(self.brush())
			opacity = painter.opacity()
			for path, alpha in pieces:
				painter.setOpacity(opacity*alpha)
				painter.drawPath(path)
			painter.setOpacity(opacity)
			return
		super().paint(painter, option, widget)


class MoonRealistic(QGraphicsItem):
	"""The photographic Moon (`look: realistic`): NASA's surface with the real slopes, lit from the sun's direction.

	`lib/moonrealistic.py` makes the picture at the device's own resolution, once for each phase, turn, size and look;
	a paint is one `drawImage`. It stands where `MoonFront` does and takes its place (the flat paths are hidden).
	"""
	if TYPE_CHECKING:
		def parentItem(self) -> 'Moon':
			...

	CACHE = 4

	def __init__(self, parent: 'Moon'):
		super().__init__()
		self.setParentItem(parent)
		self.setAcceptHoverEvents(False)
		self.setAcceptedMouseButtons(Qt.NoButton)
		self.setZValue(1)
		self._pictures: dict = {}

	def boundingRect(self) -> QRectF:
		r = self.parentItem().radius + 2
		return QRectF(-r, -r, 2*r, 2*r)

	def invalidate(self):
		self._pictures.clear()
		self.prepareGeometryChange()
		self.update()

	def picture(self, scale: float) -> QImage | None:
		moon = self.parentItem()
		look = moon.moonLook()
		radius = moon.radius*scale
		if radius < 1:
			return None
		key = (round(radius, 1), round(moon.phase, 1), round(moon.getAngle(), 1), look)
		if (image := self._pictures.get(key)) is None:
			try:
				pixels = np.ascontiguousarray(moonrealistic.sprite(radius, moon.phase, moon.getAngle(), look))
			except Exception as error:  # a missing texture must not take the board down
				log.error(f'moon: the realistic look failed ({error!r}); drawing the flat one')
				moon.look = 'flat'
				return None
			h, w = pixels.shape[:2]
			image = QImage(pixels.data, w, h, 4*w, QImage.Format.Format_RGBA8888).copy()
			if len(self._pictures) >= self.CACHE:
				self._pictures.pop(next(iter(self._pictures)))
			self._pictures[key] = image
		return image

	def paint(self, painter: QPainter, option, widget = None):
		tW = painter.worldTransform()
		scale = min(tW.m11(), tW.m22()) or 1.0
		if (image := self.picture(scale)) is None:
			return
		painter.setRenderHint(QPainter.SmoothPixmapTransform)
		w, h = image.width()/scale, image.height()/scale
		painter.drawImage(QRectF(-w/2, -h/2, w, h), image)


class MoonGlowEffect(QGraphicsDropShadowEffect):
	def __init__(self, parent, strength):
		super().__init__(None)
		self.surface = parent
		self.setBlurRadius(strength)
		self.setColor(Color.role('moon-glow').QColor)
		self.setOffset(QPointF(0, 0))


class Moon(Panel, tag="moon"):
	moonFull: QPainterPath
	moonPath: QPainterPath
	_date: datetime
	_phase: float
	_glow: bool
	_glowStrength: float
	rotation: float
	_interval = timedelta(minutes=5)

	__exclude__ = {..., 'items'}
	occludesStarsDefault = True


	def contentAspect(self) -> float:
		"""A disc: as wide as it is tall, so a flex `basis: auto` gives it a square."""
		return 1.0

	def starOcclusion(self) -> QPainterPath:
		"""The moon's disc: stars do not shine through it, whatever tint its dark side has."""
		return self.moonFull.mapToScene(self.moonFull.path())

	valueChanged = Signal(float)

	def __init__(self, *args, **kwargs):
		self.__phase = 0
		self._look = 'flat'
		self._moonLook = moonrealistic.MoonLook()
		self.__rotate = True
		self._facing: float | None = None
		self.lat, self.lon = userConfig.loc
		self._date = datetime.now(userConfig.tz)
		self.refreshData()
		self._glow = True
		self._glowStrength = 0.5
		self.timer = QTimer(interval=1000*60*15)
		self.timer.setTimerType(Qt.VeryCoarseTimer)
		super(Moon, self).__init__(*args, **kwargs)
		self.timer.timeout.connect(self.updateMoon)
		self.setFlag(self.GraphicsItemFlag.ItemHasNoContents)
		self.moonFull.setParentItem(self)
		self.moonPath.setParentItem(self)
		self.moonPath.setPos(self.boundingRect().center())
		self.scene().view.resizeFinished.connect(self.refresh)

		self.timer.start()
		self._acceptsChildren = False
		self.updateMoon()
		theme.on_change(self._followTheme, call_now=False)

	def _followTheme(self, active=None):
		"""Retint the lit face, the dark side and the glow from the theme's `moon`, `moon-shade` and `moon-glow`."""
		self.moonFull.setBrush(QBrush(Color.role('moon-shade').QColor))
		self.moonPath.setBrush(Color.role('moon').QColor)
		if effect := self.moonPath.graphicsEffect():
			effect.setColor(Color.role('moon-glow').QColor)
		self.update()

	def refresh(self):
		self.setRect(self.rect())

	def __rich_repr__(self):
		yield 'phase', self.phase
		yield 'phaseName', self._moonInfo.phase_name()
		yield 'rotation', Angle(self.getAngle())
		yield 'date', self._date
		yield 'nextRefresh', str(Time.Millisecond(self.timer.remainingTime()).s.auto)
		yield from super().__rich_repr__()

	@property
	def isEmpty(self):
		return False

	@cached_property
	def moonFull(self) -> MoonBack:
		return MoonBack(self)

	@cached_property
	def moonPath(self) -> MoonFront:
		return MoonFront(self)

	@cached_property
	def moonReal(self) -> MoonRealistic:
		return MoonRealistic(self)

	@cached_property
	def _moonInfo(self) -> MoonInfo:
		return MoonInfo(self.deg2dms(self.lat), self.deg2dms(self.lon))

	@property
	def visibleWidth(self):
		return self.marginRect.width()

	@property
	def visibleHeight(self):
		return self.marginRect.height()

	@property
	def radius(self) -> float:
		return min(*self.marginRect.size().toTuple())/2

	@StateProperty(default=True, allowNone=False, dependencies={'glowStrength'})
	def glow(self) -> bool:
		return self._glow

	@glow.setter
	def glow(self, value):
		self._glow = value
		if moonPath := getattr(self, "moonPath", None):
			if value:
				if effect := moonPath.graphicsEffect():
					effect.setEnabled(True)
				else:
					moonPath.setGraphicsEffect(MoonGlowEffect(self.moonPath, self.glowStrength))
			else:
				if effect := moonPath.graphicsEffect():
					effect.setEnabled(False)

	@StateProperty(default=0.2, allowNone=False)
	def glowStrength(self) -> float:
		return self._glowStrength

	@glowStrength.setter
	def glowStrength(self, value: float):
		self._glowStrength = max(value, 0)
		if not self._glowStrength:
			self.glow = False
			return
		if moonPath := getattr(self, "moonPath", None):
			if effect := moonPath.graphicsEffect():
				effect.setBlurRadius(value*self.radius)

	@glowStrength.condition
	def glowStrength(value: float):
		return value > 0

	@glowStrength.condition
	def glowStrength(self):
		return self._glow

	@StateProperty(default=timedelta(minutes=5), allowNone=False)
	def interval(self) -> timedelta:
		interval = self.timer.interval()
		if interval < 0:
			interval = 0
		return timedelta(seconds=interval/1000)

	@interval.setter
	def interval(self, value: timedelta):
		if timer := getattr(self, "timer", None):
			timer.stop()
			timer.setInterval(1000*value.total_seconds())
			timer.start()

	@interval.decode
	def interval(value: dict | int) -> timedelta:
		match value:
			case dict(value):
				return timedelta(**value)
			case int(value):
				return timedelta(minutes=value)
			case _:
				raise ValueError(f"Invalid interval: {value}")

	@StateProperty(default=None, allowNone=False, after=refresh)
	def alignment(self) -> Alignment | None:
		return self._alignment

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

	@property
	def nextUpdate(self) -> Time:
		return Time.Millisecond(self.timer.remainingTime()).s.auto

	def refreshData(self):
		self._date = now()
		self._moonInfo.update(tuple(self._date.timetuple()[:-3]))
		self._phase = moonPhaseAngle(self._date)

	def updateMoon(self):
		self.refreshData()
		self.redrawMoon()
		UILogger.verbose(f"Moon Updated: nextUpdate={self.nextUpdate!s}, phase={Percentage(self._moonInfo.fractional_phase())!s}, angle={Angle(self.getAngle())!s}", verbosity=4)

	def redrawMoon(self):
		self.moonPath.draw()
		self.moonFull.draw()
		if 'moonReal' in self.__dict__ and self._look == 'realistic':
			self.moonReal.update()

	@StateProperty(default=True, allowNone=False, after=redrawMoon)
	def rotate(self) -> bool:
		return self.__rotate

	@rotate.setter
	def rotate(self, value: bool):
		self.__rotate = value

	LOOKS = ('flat', 'realistic')

	def applyLook(self):
		"""Show the picture or the flat paths, whichever `look` names."""
		if 'moonPath' not in self.__dict__:
			return
		real = self._look == 'realistic'
		self.moonPath.setVisible(not real)
		self.moonFull.setVisible(not real)
		if real:
			self.moonReal.setPos(self.moonPath.pos())
			self.moonReal.invalidate()
		elif 'moonReal' in self.__dict__:
			self.moonReal.setVisible(False)
			return
		self.moonReal.setVisible(real)


	@StateProperty(default='flat', allowNone=False, after=applyLook)
	def look(self) -> str:
		"""`flat` (the plain lit disc, the default) or `realistic` (NASA's surface lit from the sun; settings below)."""
		return self._look

	@look.setter
	def look(self, value: str):
		self._look = value

	@look.decode
	def look(value: str) -> str:
		value = str(value).lower()
		if value not in Moon.LOOKS:
			raise ValueError(f"look must be one of {', '.join(Moon.LOOKS)}, not {value!r}")
		return value

	def moonLook(self) -> moonrealistic.MoonLook:
		return self._moonLook

	def _setLook(self, name: str, value: float):
		low, high = moonrealistic.MoonLook.RANGES[name]
		self._moonLook = replace(self._moonLook, **{name: min(max(float(value), low), high)})
		if getattr(self, '_look', 'flat') == 'realistic' and 'moonReal' in self.__dict__:
			self.moonReal.invalidate()

	@StateProperty(default = 1.0, allowNone = False)
	def brightness(self) -> float:
		"""0.5 to 1.5: gain on the lit face (`look: realistic`)."""
		return self._moonLook.brightness

	@brightness.setter
	def brightness(self, value: float):
		self._setLook('brightness', value)

	@StateProperty(default = 1.0, allowNone = False)
	def contrast(self) -> float:
		"""0.5 to 1.8: how far maria and highlands are pulled apart."""
		return self._moonLook.contrast

	@contrast.setter
	def contrast(self, value: float):
		self._setLook('contrast', value)

	@StateProperty(default = 0.0, allowNone = False)
	def warmth(self) -> float:
		"""-1 (cool) to 1 (warm)."""
		return self._moonLook.warmth

	@warmth.setter
	def warmth(self, value: float):
		self._setLook('warmth', value)

	@StateProperty(default = 1.5, allowNone = False)
	def softness(self) -> float:
		"""0 to 2: how gradually the surface turns dark towards the terminator."""
		return self._moonLook.softness

	@softness.setter
	def softness(self, value: float):
		self._setLook('softness', value)

	@StateProperty(default = 0.7, allowNone = False)
	def fade(self) -> float:
		"""0.2 to 1.5: how gently the lit face fades into the sky; higher is longer and softer."""
		return self._moonLook.fade

	@fade.setter
	def fade(self, value: float):
		self._setLook('fade', value)

	@StateProperty(default = 1.0, allowNone = False)
	def earthshine(self) -> float:
		"""0 to 3: the blue glow of the dark side, which only a thin phase shows."""
		return self._moonLook.earthshine

	@earthshine.setter
	def earthshine(self, value: float):
		self._setLook('earthshine', value)

	@StateProperty(default = 1.0, allowNone = False)
	def detail(self) -> float:
		"""0 to 2: crater relief."""
		return self._moonLook.detail

	@detail.setter
	def detail(self, value: float):
		self._setLook('detail', value)

	@StateProperty(key='facing', default=None, after=redrawMoon)
	def facing(self) -> float | None:
		"""The compass bearing of the sky picture this Moon sits in, or None.

		None leaves the disc as it has always been drawn: the Moon as the eye sees it, zenith up. A bearing turns it
		by the picture's roll at the Moon's own place in the sky, so its north agrees with a sky picture facing that
		way; the item's setting wins over the sky's, which wins over `[Display] facing-direction` (`lib/facing.py`).
		"""
		return self._facing

	@facing.setter
	def facing(self, value: float | None):
		self._facing = value

	@facing.decode
	def facing(self, value) -> float | None:
		return facingLib.parseFacing(value, 'facing')

	def pictureRoll(self) -> float:
		"""How far the sky picture the display shows is turned at the Moon: degrees clockwise, 0 when no facing is set."""
		try:
			bearing = facingLib.resolveFacing(self._facing, facingLib.skyFacing(), default=None)
		except facingLib.FacingError as error:
			log.error(f'moon: {error}; drawing it zenith up')
			return 0.0
		if bearing is None:
			return 0.0
		altitude, azimuth = moonPosition(self.lat, self.lon, self._date)
		rect = self.rect()
		tilt = skymap.viewTilt(rect.width(), rect.height(), 120.0)  # the sky picture's default width
		return skymap.screenRoll(altitude, azimuth, math.radians(bearing), tilt)

	def getAngle(self) -> float:
		"""
		Clockwise rotation, in degrees, for the lit shape so the Moon looks as it does in the sky
		to an observer at the configured location (zenith up, facing the Moon).
		The shape is drawn lit on the right when waxing and on the left when waning.
		With a `facing` set the disc is turned with the sky picture, so its north agrees with it.
		"""

		if not self.__rotate:
			return 0.0

		litSide = -brightLimbFromZenith(self.lat, self.lon, self._date)
		drawnSide = 90 if self._phase < 180 else 270
		return (litSide + self.pictureRoll() - drawnSide)%360

	@staticmethod
	def deg2dms(dd: float) -> Tuple[float, float, float]:
		mnt, sec = divmod(dd*3600, 60)
		deg, mnt = divmod(mnt, 60)
		return deg, mnt, sec

	@property
	def phase(self):
		return self._phase

	def setRect(self, rect):
		super().setRect(rect)
		pos = rect.center().toTuple()
		moon_width = self.radius * 2
		w_diff = rect.width() - moon_width
		h_diff = rect.height() - moon_width
		try:
			pos = [k - (i * j) for i, j, k in zip(self.alignment.multipliersCentered, (w_diff, h_diff), pos)]
		except AttributeError:
			pass
		# self.setPos(*pos)

		self.moonPath.setPos(*pos)
		self.moonPath.draw()
		self.moonFull.setPos(*pos)
		self.moonFull.draw()
		if 'moonReal' in self.__dict__:
			self.moonReal.setPos(*pos)
			self.moonReal.invalidate()

		self.setCacheMode(QGraphicsItem.CacheMode.ItemCoordinateCache)
		if self.glow and (effect := self.moonPath.graphicsEffect()):
			effect.setBlurRadius(self.glowStrength*self.radius)
			effect.updateBoundingRect()
			effect.update()
