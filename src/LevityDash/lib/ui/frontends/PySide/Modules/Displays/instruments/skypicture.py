"""`type: sky-picture`: the sky as a painting, from the sun's height and how much cloud there is, with the sun or moon.

```yaml
- type: sky-picture
  sun: astronomy.sun.elevation                # degrees above the horizon; a key or an expression
  cover: environment.clouds.cover.cover       # total cloud; a key, or an expression that gives percent
  moon: true                                  # show the moon after dark while it is up
  geometry: {x: 0, y: 0, width: 100%, height: 100%}
```

It is all light (the glass is tinted and lit by it) and fades out towards the foot, where words go. The painting is made
on a worker thread (`lib/ui/slabs/skypaint.py`); the last one stays up until the next is ready.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

import numpy as np
import unitcorn as wu
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QRadialGradient

from LevityDash.lib import moonrealistic
from LevityDash.lib.config import userConfig
from LevityDash.lib.plugins.expressions import Expression
from LevityDash.lib.moonorientation import brightLimbFromZenith, moonIllumination, moonPhaseAngle, moonPosition
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.base import Instrument, log
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.feed import openValue
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.loader import Loader, toImage
from LevityDash.lib.ui.slabs.ground import smooth, upscale
from LevityDash.lib.ui.slabs.skypaint import MOON_RADIUS, PLACE, REFERENCE, SUN_RADIUS, moonVeil, paintSky, sunStops, sunStrength

__all__ = ['SkyPicture']

SUN_KEY = 'astronomy.sun.elevation'
COVER_KEY = 'environment.clouds.cover.cover'
#: The most picture pixels per design unit worth painting; the clouds hold no finer detail.
MAX_SCALE = 2.0


def sunStep(sun: float) -> float:
	"""Whole degrees near the horizon, where the colours move; coarser away from it; nothing changes below -12."""
	sun = max(-12.0, min(60.0, sun))
	return float(round(sun)) if abs(sun) < 15 else 5.0*round(sun/5)


def moonNow(when: datetime) -> tuple[float, float, float, float]:
	"""`(height in degrees, lit share, phase angle, picture turn)` of the moon at the configured place."""
	phase = moonPhaseAngle(when)
	try:
		lat, lon = userConfig.loc
		lat, lon = float(lat), float(lon)
		height = float(np.degrees(moonPosition(lat, lon, when)[0]))
		tilt = (-brightLimbFromZenith(lat, lon, when) - (90 if phase < 180 else 270))%360
		return height, moonIllumination(lat, lon, when), phase, tilt
	except Exception:  # noqa: BLE001 - no place set: show it anyway, lit side as in the northern sky
		return 45.0, float((1 - np.cos(np.radians(phase)))/2), phase, 0.0


def paintMoon(radius: float, phase: float, tilt: float, cover: float) -> np.ndarray:
	"""The photographic moon with the cloud across it, straight RGBA."""
	sprite = np.array(moonrealistic.sprite(radius, phase, tilt))
	width = sprite.shape[0]
	disc = max(2, round(2*radius))
	veil = upscale(moonVeil(disc, cover)[..., None], disc, disc)[..., 0]
	pad = max(0, width - disc)
	veil = np.pad(veil, (pad//2, pad - pad//2), mode='edge')[:width, :width]
	sprite[..., 3] = (sprite[..., 3]*veil + .5).astype(np.uint8)
	return sprite


class SkyPicture(Instrument, tag='sky-picture'):
	#: The moon moves and the sun key may be slow to say so.
	clockSeconds = 60

	def __init__(self, *args, **kwargs):
		self._sunKey = SUN_KEY
		self._coverKey = COVER_KEY
		self._moon = True
		self._connected: dict[str, Optional[str]] = {}
		self._numbers: dict[str, float] = {}
		self._feeds: dict[str, object] = {}
		self._shown: Optional[dict] = None
		self._wanted = None
		self._failed = None
		self._busy = False
		self._loader = Loader(workers=1)
		self._later = QTimer(singleShot=True, interval=0)
		self._later.timeout.connect(self._refresh)
		super().__init__(*args, **kwargs)
		self._later.start()

	# -- readings --

	def connectReadings(self) -> None:
		# a plain key is followed as the source holds it, because a percentage says what it is; a float would be 0..1
		for name, text in (('sun', self._sunKey), ('cover', self._coverKey)):
			if self._connected.get(name, ...) == text:
				continue
			self._close(name)
			self._connected[name] = text
			if not text:
				continue
			try:
				if Expression.parse(text).plainKey is not None:
					self.followNow(name, text)
				else:
					def got(value, name=name):
						self._numbers[name] = value
						self.changed()

					self._feeds[name] = openValue(text, got)
			except Exception as error:  # noqa: BLE001 - a bad key must not abort the dashboard load
				log.warning(f'SkyPicture {name} {text!r}: {error!r}; it shows no data')

	def _close(self, name: str) -> None:
		self.followNow(name, None)
		self._numbers.pop(name, None)
		if (feed := self._feeds.pop(name, None)) is not None:
			feed.close()

	def reading(self, name: str) -> Optional[float]:
		"""The sun's height in degrees, or the cover in percent; None when there is nothing."""
		value = self.current(name)
		if value is None:
			value = self._numbers.get(name)
		try:
			out = float(value)
		except (TypeError, ValueError):
			return None
		if isinstance(value, wu.Percentage):
			out *= 100
		return out if np.isfinite(out) else None

	def _rewire(self):
		self.connectReadings()
		self.changed()

	# -- making the picture --

	def changed(self, *args):
		if (later := self.__dict__.get('_later')) is not None:
			later.start()
		super().changed()

	def setRect(self, *args, **kwargs):
		super().setRect(*args, **kwargs)
		if (later := self.__dict__.get('_later')) is not None:
			later.start()

	def _job(self) -> Optional[tuple]:
		"""Everything the picture depends on, rounded to the steps it is remade at."""
		unit = self.unit
		rect = self.rect()
		width, height = rect.width()/unit, rect.height()/unit
		if rect.width() < 2 or rect.height() < 2:
			return None
		wall = self.wall
		views = self.scene().views() if self.scene() is not None else []
		ratio = (views[0].devicePixelRatioF() if views else 1.0)*(wall.pictureScale if wall is not None else 1.0)
		scale = round(max(.5, min(MAX_SCALE, unit*ratio)), 2)
		day = self.day
		sun = self.reading('sun')
		sun = sunStep(sun if sun is not None else 30.0 if day else -30.0)
		cover = 5.0*round(max(0.0, min(100.0, self.reading('cover') or 0.0))/5)
		moon, moonlight = None, 0.0
		dark = float(smooth(2.0, 6.0, -sun))
		if self._moon and dark > 0:
			altitude, lit, phase, tilt = moonNow(self.now())
			shown = dark*float(smooth(-.5, 6.0, altitude))
			if shown > .02:
				size = MOON_RADIUS*min(1.0, width/REFERENCE[0], height/REFERENCE[1])
				moon = (round(size*scale, 1), 2*round(phase/2), 3*round(tilt/3), round(shown, 1))
				moonlight = round(shown*(.35 + .65*lit), 1)
		return round(width*scale), round(height*scale), scale, sun, cover, moon, moonlight, day

	def _refresh(self):
		if self._busy:
			return  # the finished one looks again
		try:
			job = self._job()
		except Exception as error:  # noqa: BLE001
			log.exception(f'SkyPicture: {error!r}')
			return
		if job is None or job == self._failed or (self._shown is not None and self._shown['job'] == job):
			return
		width, height, scale, sun, cover, moon, moonlight, day = job

		def work():
			sky = paintSky(width, height, sun, cover, scale=scale, moonlight=moonlight, pale=day)
			out = {'job': job, 'sky': toImage(sky), 'moon': None, 'sun': sunStrength(sun, cover)}
			if moon is not None:
				radius, phase, tilt, shown = moon
				try:
					out['moon'] = toImage(paintMoon(radius, phase, tilt, cover))
					out['moonAlpha'] = .92*shown
				except Exception as error:  # noqa: BLE001 - a missing texture still leaves the sky
					log.error(f'SkyPicture: no moon: {error!r}')
			return out

		self._busy = True
		self._loader.request(job, work, self._made)

	def _made(self, job, result, error):
		self._busy = False
		if error is not None:
			self._failed = job
			log.error(f'SkyPicture: could not paint the sky: {error!r}')
		else:
			self._shown = result
			Instrument.changed(self)
		self._later.start()

	# -- painting --

	def paintLight(self, painter: QPainter, rect: QRectF) -> None:
		# the theme or the screen may have changed without anyone saying so; asking again costs nothing
		if not self._later.isActive() and not self._busy:
			self._later.start()
		shown = self._shown
		if shown is None:
			return
		painter.drawImage(rect, shown['sky'])
		painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
		at = QPointF(rect.left() + PLACE[0]*rect.width(), rect.top() + PLACE[1]*rect.height())
		scale, sun = shown['job'][2], shown['job'][3]
		if shown['sun'] > .01:
			radius = SUN_RADIUS*min(1.0, rect.width()/REFERENCE[0], rect.height()/REFERENCE[1])
			glow = QRadialGradient(at, radius)
			for stop, (r, g, b, a) in sunStops(sun):
				glow.setColorAt(stop, QColor(r, g, b, round(255*a*shown['sun'])))
			painter.fillRect(QRectF(at.x() - radius, at.y() - radius, 2*radius, 2*radius), glow)
		if shown['moon'] is not None:
			image = shown['moon']
			side = image.width()/scale
			painter.setOpacity(painter.opacity()*shown['moonAlpha'])
			painter.drawImage(QRectF(at.x() - side/2, at.y() - side/2, side, side), image)

	def delete(self):
		self._later.stop()
		self._loader.close()
		for name in list(self._feeds):
			self._close(name)
		return super().delete()

	# -- settings --

	@StateProperty(key='sun', default=SUN_KEY, after=_rewire)
	def sunKey(self) -> Optional[str]:
		"""The sun's height in degrees."""
		return self._sunKey

	@sunKey.setter
	def sunKey(self, value: Optional[str]):
		self._sunKey = value

	@StateProperty(key='cover', default=COVER_KEY, after=_rewire)
	def coverKey(self) -> Optional[str]:
		"""Total cloud cover in percent."""
		return self._coverKey

	@coverKey.setter
	def coverKey(self, value: Optional[str]):
		self._coverKey = value

	@StateProperty(key='moon', default=True, allowNone=False, after=changed)
	def moonShown(self) -> bool:
		"""Draw the moon after dark while it is above the horizon."""
		return self._moon

	@moonShown.setter
	def moonShown(self, value: bool):
		self._moon = bool(value)
