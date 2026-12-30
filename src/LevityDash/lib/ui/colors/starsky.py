"""Draws the real night sky (``lib/skymap.py``) for a dashboard's ground.

Stars are splatted into a float image at the screen's own pixel density (so a 2x display gets 2x the pixels, not a
scaled-up 1x picture). The few hundred bright ones each get a tight core, a faint skirt and on the brightest a halo and
glints, with a touch of lateral chromatic aberration; the tens of thousands of faint ones (to magnitude 8, the dust a
long exposure shows) are one vectorised pass of tiny Gaussians. Brightness follows each star's flux through a tone
curve, dimmed by the air it shines through near the horizon, and colour follows its B-V index.

Everything — stars, planets, the moon — is drawn into one linear buffer and tone-mapped once at the end (an ACES
shoulder on the luminance, its one scalar on all three channels, so colour survives and a bright core goes white by
being bright rather than by being painted over). The image's alpha is a draw mask, not a brightness, and the layer is
composited as added light: glow over a bright dawn ground is light, not a grey sheet.

Under them is the Milky Way, sampled from a photograph of the whole galaxy (NASA's Deep Star Maps, built from ESA's Gaia
star counts; ``resources/data/milkyway.jpg``, galactic coordinates) at the place each pixel looks at, so the dust lanes,
the Rift, the bright Sagittarius clouds and the Magellanic Clouds are where they are in the real sky, plus a trace of
airglow low on the horizon. The picture is dithered so its faint gradients do not band.

Building takes a moment of numpy, so it runs on a worker thread (unless the sky is pinned for a render) and the old
picture stays until the new one arrives; a repaint in between is one ``drawPixmap``.
"""
from __future__ import annotations

import math
import time
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Callable, Optional

import numpy as np
from PySide6.QtCore import QObject, QRectF, QRunnable, QThreadPool, Qt, Signal
from PySide6.QtGui import QImage, QPainter, QPainterPath, QPixmap

from LevityDash.lib import skymap
from LevityDash.lib.log import LevityLogger
from LevityDash.lib.ui.colors import backdrop

_skyLog = LevityLogger.getChild('Sky')

#: How often the sky is redrawn as it turns (it moves a quarter of a degree a minute).
REFRESH = 300
#: Naked-eye colours: Venus white with a trace of cream, Mars ruddy orange, Jupiter cream, Saturn pale gold. Already as pale as the eye
#: sees them, so a planet is not whitened again the way a star is (see ``_splat``).
PLANET_COLORS = {'Venus': (255, 248, 228), 'Mars': (255, 135, 85), 'Jupiter': (255, 226, 180), 'Saturn': (250, 222, 165), 'Mercury': (236, 232, 222)}
#: Photographic tone curve: the exposure (how much light full display is) and the gamma the display is encoded with. The
#: curve is ACES': it runs on the pixel's *luminance* and the one scalar it gives is applied to all three channels, so the
#: colour ratios (the hue) survive; a per-channel curve would bleach every bright body to white, which is what a separate
#: "whitening" pass used to make worse.
EXPOSURE, GAMMA = 2.4, 2.2
#: Linear luminance (Rec. 709), the one channel the tone curve's knee is measured on.
LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32).reshape(3, 1, 1)
#: Stars brighter than this are drawn one by one (core, skirt, halo, aberration); fainter ones in one vectorised pass.
BRIGHT = 4.5
#: The default view: facing south, this many degrees across. ``star-view: all-sky`` is the whole dome overhead instead.
VIEW_AZIMUTH, VIEW_FOV = 180.0, 120.0
#: Magnitudes lost per airmass: low stars dim (and the faint ones vanish) in the thick air near the horizon.
EXTINCTION = 0.28
AIRGLOW = (0.40, 0.75, 0.62)

#: The Milky Way picture: galactic longitude 0 in the middle, increasing to the left; latitude +50 at the top to -50 at
#: the bottom. Its pixels are an asinh stretch of linear light; MW_STRETCH undoes it.
MILKY_WAY = Path(__file__).resolve().parents[3] / 'resources' / 'data' / 'milkyway.jpg'
MW_STRETCH, MW_TOP = 0.02, 0.9089218378067017
MW_LATITUDE = 50.0
#: How bright the Milky Way is drawn against the stars (linear light, before the tone curve).
MW_GAIN = 1.0


def _lin(rgb) -> np.ndarray:
	return (np.asarray(rgb, dtype=np.float32) / 255.0) ** 2.2


def _tone(light: np.ndarray) -> np.ndarray:
	"""Linear light to the display (0-1), once, at the end of the build: exposure, the ACES shoulder on the luminance,
	that one scalar on every channel (so a warm star's core goes white by being bright, not by being painted over), and
	the display gamma. Bright light keeps rising instead of flattening to a plate, so a body stays a dot."""
	# A sky is mostly black: the curve below maps no light to no light, so only the pixels that have some pay for it
	# (a few percent of the picture, where it used to be every pixel: this was the largest cost of a build).
	flat = light.reshape(3, -1)
	lit = np.flatnonzero((flat != 0).any(axis=0))
	lit_tone = _toneLit(flat[:, lit])
	out = np.zeros(flat.shape, dtype=lit_tone.dtype)
	out[:, lit] = lit_tone
	return out.reshape(light.shape)


def _toneLit(light: np.ndarray) -> np.ndarray:
	x = light * EXPOSURE
	l = np.maximum((x * LUMA.reshape(3, 1)).sum(axis=0, keepdims=True), 0.0)
	shoulder = l * (2.51 * l + 0.03) / (l * (2.43 * l + 0.59) + 0.14)
	scaled = x * (shoulder / np.maximum(l, 1e-5))
	top = np.maximum(scaled.max(axis=0, keepdims=True), 1.0)  # only a body brighter than display white is normalised
	return np.clip(scaled / top, 0.0, 1.0) ** (1.0 / GAMMA)


def _jitter(x: float, y: float) -> float:
	"""A stable 0-1 number per place, so no two stars come out the same size."""
	v = math.sin(x * 12.9898 + y * 78.233) * 43758.5453
	return v - math.floor(v)


def _gauss(acc: np.ndarray, px: float, py: float, sigma: float, amp: np.ndarray, reach: float = 4.0, channel: Optional[int] = None) -> None:
	"""Add ``amp`` (an RGB triple) times a Gaussian of ``sigma`` device pixels, centred on a sub-pixel position
	(to one colour ``channel`` only, when given: ``amp`` is then that channel's number)."""
	n = int(math.ceil(reach * sigma)) + 1
	height, width = acc.shape[1:]
	x0, x1, y0, y1 = max(0, int(math.floor(px)) - n), min(width, int(math.floor(px)) + n + 1), max(0, int(math.floor(py)) - n), min(height, int(math.floor(py)) + n + 1)
	if x0 >= x1 or y0 >= y1:
		return
	gx = np.exp(-((np.arange(x0, x1, dtype=np.float32) + 0.5 - px) ** 2) / (2 * sigma * sigma))
	gy = np.exp(-((np.arange(y0, y1, dtype=np.float32) + 0.5 - py) ** 2) / (2 * sigma * sigma))
	patch = gy[:, None] * gx[None, :]
	if channel is None:
		acc[:, y0:y1, x0:x1] += amp[:, None, None] * patch[None]
	else:
		acc[channel, y0:y1, x0:x1] += amp * patch


#: Lateral chromatic aberration: red lands this share further out from the centre of the picture than green, blue this much
#: further in, so a star's colours part more towards the corners (0.0008 is about 2 pixels at the edge of a 2x screen).
ABERRATION = 0.0008


def _fringe(acc, px, py, sigma, amp, aberration, centre, reach=4.0):
	"""``_gauss`` with the three colours at slightly different distances from ``centre`` (see ABERRATION)."""
	if not aberration:
		_gauss(acc, px, py, sigma, amp, reach)
		return
	dx, dy = px - centre[0], py - centre[1]
	for channel, shift in ((0, 1.0), (1, 0.0), (2, -1.0)):
		k = 1.0 + aberration * shift
		_gauss(acc, centre[0] + dx * k, centre[1] + dy * k, sigma, float(amp[channel]), reach, channel)


#: One bloom for everything bright (stars, planets, the moon): a skirt of 2.6 and a halo of 7 core widths round the core,
#: this share of the core's peak. Small, because the brightness setting multiplies light: at the top of the range this is
#: still a glow a few pixels wide, not a disc. The layer's alpha is a coverage mask (see ``_spot``), so glow is added
#: light, never a semi-transparent grey painted over the ground.
BLOOM_SKIRT, BLOOM_HALO = 0.020, 0.004


def _bloom(acc, px, py, size, tint, peak, aberration=0.0, centre=(0, 0), wide=True) -> None:
	"""The glow round a bright body, the same law for all: widths follow the core's ``size``, light follows its ``peak``."""
	_fringe(acc, px, py, size * 2.6, tint * peak * BLOOM_SKIRT, aberration, centre)
	if wide:
		_fringe(acc, px, py, size * 7.0, tint * peak * BLOOM_HALO, aberration, centre, reach=3.0)


def _spot(cover: np.ndarray, px: float, py: float, sigma: float, amp: float) -> None:
	"""Mark the pixels a body covers. Alpha is this draw mask, not the light: a faint halo must not be a see-through
	sheet over the ground (that is what turned glow into grey haze at dawn)."""
	_gauss(cover, px, py, sigma, amp, channel=0)


#: A planet's core is a fixed, small, crisp dot: its radius never follows its brightness, so Venus cannot swallow its
#: neighbours however high the brightness setting goes. Logical pixels (multiplied by the screen scale).
PLANET_CORE, PLANET_CORE_MAX = 0.95, 1.6


def _splat(light, cover, px, py, mag, rgb, fade, scale, planet=False, aberration=0.0, centre=(0, 0), bv=None, crisp=False):
	"""One bright star (or planet): a core, a faint skirt, a halo on the brightest and glints on the very brightest.
	Its colour is ``rgb`` (0-255) or, for a star, its B-V index ``bv``, more saturated the brighter it is."""
	flux = 10 ** (-0.4 * 0.45 * (mag - 1.5))
	peak = min(flux, 6.0) * fade * (1.0 + 0.25 * (planet))
	size = (0.7 + 0.3 * scale) * (0.5 + 0.16 * max(0.0, 3.5 - mag)) * (0.88 + 0.24 * _jitter(px, py))
	size = min(size, 1.35 * scale)  # a star's core keeps a pixel or two whatever its brightness
	if planet:  # a planet is a small, steady, crisp dot, not a star's blown-out blob: Venus must not swallow its neighbours
		size = min(PLANET_CORE_MAX * scale, PLANET_CORE * scale * (1.0 + 0.03 * max(0.0, -mag)))
		peak = min(flux, 2.0) * fade
	whiteness = 0.06 if planet else 0.40 - 0.22 * min(1.0, flux)
	if rgb is None:
		rgb = skymap.color(float(skymap.kelvin(bv)), 0.0)
	tint = _lin(tuple(int(round(c + (255 - c) * whiteness)) for c in rgb))
	tint = tint / tint.max()
	_fringe(light, px, py, size, tint * peak, aberration, centre)
	_bloom(light, px, py, size, tint, peak * (0.5 if planet else 1.0), aberration, centre, wide=not crisp and flux > 0.7)
	_spot(cover, px, py, size, 1.0)
	_spot(cover, px, py, size * 2.6, 0.45)
	if not crisp and flux > 0.7:
		_spot(cover, px, py, size * 7.0, 0.18)
	if crisp:
		return
	if mag < 0.3 and not planet:
		_glints(light, px, py, size, tint * peak * 0.05)


def _glints(acc, px, py, size, amp) -> None:
	"""Very faint diffraction spikes on the few brightest stars: a thin cross, fading with distance."""
	length = size * 16
	n = int(length)
	height, width = acc.shape[1:]
	ix, iy = int(px), int(py)
	for axis in (0, 1):
		for step in range(-n, n + 1):
			x, y = (ix + step, iy) if axis == 0 else (ix, iy + step)
			if 0 <= x < width and 0 <= y < height:
				acc[:, y, x] += amp * math.exp(-abs(step) / (length * 0.32))


def _extinct(alt) -> np.ndarray:
	"""Magnitudes added by the air at altitude ``alt``."""
	return EXTINCTION * (np.minimum(skymap.airmass(alt), 12.0) - 1.0)


@lru_cache(maxsize=4)
def _tints(whiteness: float) -> np.ndarray:
	"""Linear RGB (rows) for B-V from -0.4 to 2.0 in steps of 0.05, each normalised to its brightest channel."""
	rows = []
	for bv in np.arange(-0.4, 2.0001, 0.05):
		tint = _lin(skymap.color(float(skymap.kelvin(bv)), whiteness))
		rows.append(tint / tint.max())
	return np.array(rows, dtype=np.float32)


def _tint(bv, whiteness: float) -> np.ndarray:
	return _tints(whiteness)[np.clip(np.round((np.asarray(bv) + 0.4) / 0.05).astype(int), 0, 48)]


def _peak(mag):
	"""The flux curve, flattened by a gamma so faint stars stay visible."""
	return np.minimum(10 ** (-0.4 * 0.45 * (np.asarray(mag) - 1.5)), 6.0)


def _faintPeak(mag):
	"""Below BRIGHT the curve steepens back towards the physical one, so the thousands of faint stars span a real range
	of brightness (a few distinct, most barely there) rather than one even sprinkle."""
	return _peak(BRIGHT) * 10 ** (-0.4 * 0.9 * (np.asarray(mag) - BRIGHT))


def _dust(acc: np.ndarray, px: np.ndarray, py: np.ndarray, amp: np.ndarray, sigma: float, cover: Optional[np.ndarray] = None) -> None:
	"""Add many small Gaussians at once: ``amp`` is (N, 3) peak light, positions in device pixels."""
	if not len(px):
		return
	height, width = acc.shape[1:]
	reach = 1 if sigma < 0.7 else 2
	ix, iy = np.floor(px).astype(np.int64), np.floor(py).astype(np.int64)
	star = np.arange(len(px))
	index, weight, owner = [], [], []
	for dy in range(-reach, reach + 1):
		for dx in range(-reach, reach + 1):
			x, y = ix + dx, iy + dy
			inside = (x >= 0) & (x < width) & (y >= 0) & (y < height)
			index.append((y * width + x)[inside])
			weight.append(np.exp(-((x + 0.5 - px) ** 2 + (y + 0.5 - py) ** 2) / (2 * sigma * sigma))[inside])
			owner.append(star[inside])
	index, weight, owner = np.concatenate(index), np.concatenate(weight), np.concatenate(owner)
	for channel in range(3):
		acc[channel] += np.bincount(index, weights=weight * amp[owner, channel], minlength=width * height).reshape(height, width).astype(np.float32)
	if cover is not None:  # a mote is drawn where it lands, whatever its light
		cover[0] += np.bincount(index, weights=weight, minlength=width * height).reshape(height, width).astype(np.float32)


def _frame(w: float, h: float, view: Optional[tuple]) -> tuple:
	"""``(radius, camera, altitude)`` for a picture ``w`` by ``h``: ``radius`` pixels to a unit of the chart,
	``camera`` the ``(azimuth, tilt)`` the chart is looked at from in radians (``None``: the whole sky about the zenith)
	and ``altitude`` a function from chart points to altitude in radians. ``view`` is ``(azimuth, fov)`` in degrees: the
	camera looks that way across ``fov`` degrees and is tilted up just far enough that the horizon runs along the bottom."""
	if view is None:
		return max(w, h) * 0.62, None, lambda x, y: math.pi / 2 - 2 * np.arctan(np.hypot(x, y))
	azimuth, fov = math.radians(view[0]), math.radians(view[1])
	radius = (w / 2) / (2 * math.tan(fov / 4))
	tilt = min(math.radians(75), 2 * math.atan(0.46 * (h / 2) / radius))
	camera = (azimuth, tilt)
	return radius, camera, lambda x, y: skymap.viewUnchart(x, y, *camera)[0]


def _visible(mag: float, sun: Optional[float]) -> float:
	"""How much of its light a body of magnitude ``mag`` keeps when the sun stands ``sun`` degrees up: the moon and
	bright planets stay in the dawn and dusk sky (Venus well into the morning), fainter ones go as the sky brightens."""
	if sun is None or sun <= -3.0:
		return 1.0
	reach = float(np.clip(6.0 + 3.0 * (-mag), 4.0, 24.0))  # the sun's height at which the body is gone
	floor = 0.6 if mag < -9 else 0.0  # the moon stays up all day, faint against the blue
	return float(max(floor, np.clip((reach - sun) / (reach + 3.0), 0.0, 1.0)))


MOON_TEXTURE = Path(__file__).resolve().parents[3] / 'resources' / 'data' / 'moon.npz'
MOON_RADIUS_KM = 1737.4
#: The moon as the eye sees it: a bright, near-white face (``MOON_BASE`` plus ``MOON_CONTRAST`` times the albedo, so the
#: maria are a soft grey), neutral colour, and crater relief (``MOON_RELIEF``) only where the light grazes.
MOON_BASE, MOON_CONTRAST, MOON_RELIEF = 0.72, 0.26, 5.0
MOON_TINT, MOON_DUSK = (1.0, 0.995, 0.985), (1.0, 0.90, 0.80)  # white; the air warms it only low down
EARTHSHINE = (0.12 * 0.62, 0.12 * 0.70, 0.12 * 0.86)


@lru_cache(maxsize=1)
def _moonTexture() -> Optional[tuple]:
	"""``(albedo, height, reach)``: the near side as an azimuthal-equidistant picture about the sub-Earth point
	(``devtools/make_moon_texture.py``), albedo 0-1, height in km, ``reach`` its radius in radians."""
	try:
		with np.load(MOON_TEXTURE) as data:
			return data['albedo'].astype(np.float32) / 255.0, data['height'].astype(np.float32), math.radians(float(data['reach']))
	except Exception:  # a missing or broken file leaves a plain lit ball
		return None


def _moonSample(image: np.ndarray, reach: float, lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
	"""Bilinear lookup of selenographic ``lat``/``lon`` (radians) in an azimuthal-equidistant ``image``."""
	from scipy import ndimage
	n = image.shape[0]
	rho = np.arccos(np.clip(np.cos(lat) * np.cos(lon), -1.0, 1.0))
	bearing = np.arctan2(np.cos(lat) * np.sin(lon), np.sin(lat))
	r = rho / reach * (n / 2)
	return ndimage.map_coordinates(image, [n / 2 - r * np.cos(bearing) - 0.5, n / 2 + r * np.sin(bearing) - 0.5], order=1, mode='nearest')


def _untone(display: np.ndarray) -> np.ndarray:
	"""The light that ``_tone`` turns into ``display``, so the moon lands on the screen at the values it was designed at.
	The curve has no closed-form inverse on the display side, so a cached grey ramp is inverted once (the moon's face is
	a near-neutral colour; the tint rides along)."""
	ramp = _untoneRamp()
	return np.interp(np.clip(display, 0.0, 0.999), ramp[0], ramp[1]).astype(np.float32)


@lru_cache(maxsize=1)
def _untoneRamp() -> tuple:
	light = np.exp(np.linspace(math.log(1e-6), math.log(64.0), 4096)).astype(np.float32)
	grey = _tone(np.repeat(light[None, :, None], 3, axis=0))[0, :, 0]
	return grey, light


def _turn(x, y, z, libration: tuple) -> tuple:
	"""From the view (x lunar east, y lunar north, z towards us) into the moon's own frame: tip by the libration in
	latitude, then turn by the one in longitude, so z lands on the selenographic point facing us."""
	b, l = libration
	y1, z1 = y * math.cos(b) + z * math.sin(b), -y * math.sin(b) + z * math.cos(b)
	return x * math.cos(l) + z1 * math.sin(l), y1, -x * math.sin(l) + z1 * math.cos(l)


def _moon(light: np.ndarray, cover: np.ndarray, px: float, py: float, radius: float, phase: float, toward: tuple, fade: float = 1.0,
          north: tuple = (0.0, -1.0), libration: tuple = (0.0, 0.0), alt: float = math.pi / 2, luminosity: float = 1.0) -> None:
	"""The moon as an illustration on a lit sphere: the NASA albedo and LOLA relief (``moon.npz``) turned to show lunar
	``north`` (a screen direction) and the ``libration`` (radians) facing us, lit from ``toward`` (the sun's screen
	direction) with the lit share ``phase``. Stars behind the disc are hidden; the dark side lets the sky through with a
	faint earthshine that only a crescent shows; low down the air dims and warms it. ``radius`` is in device pixels.
	The face is designed in display values and is put back into linear light, so the one tone map at the end lands it
	exactly there — the brightness setting does not wash it out."""
	R = max(radius, 1.0)
	cosI = float(np.clip(2 * phase - 1, -1, 1))  # cos of the phase angle: full moon 1, new -1
	sinI = math.sqrt(1 - cosI * cosI)
	n = int(math.ceil(R + 3))
	height, width = light.shape[1:]
	x0, x1, y0, y1 = max(0, int(px) - n), min(width, int(px) + n + 1), max(0, int(py) - n), min(height, int(py) + n + 1)
	if x0 >= x1 or y0 >= y1:
		return
	X = (np.arange(x0, x1, dtype=np.float32) + 0.5 - px)[None, :] / R
	Y = (np.arange(y0, y1, dtype=np.float32) + 0.5 - py)[:, None] / R
	disk = np.clip((1.0 - np.hypot(X, Y)) * R + 0.5, 0.0, 1.0)
	light[:, y0:y1, x0:x1] *= 1.0 - disk  # the moon stands in front of the stars
	cover[:, y0:y1, x0:x1] = np.maximum(cover[:, y0:y1, x0:x1], disk)  # a solid body, not a see-through wash
	nx, ny = north
	ex, ey = -ny, nx  # lunar east: on the right when north is up (we see the near side, not a mirror)
	vx, vy = X * ex + Y * ey, X * nx + Y * ny
	vz = np.sqrt(np.clip(1.0 - vx * vx - vy * vy, 0.0, 1.0))
	te, tn = toward[0] * ex + toward[1] * ey, toward[0] * nx + toward[1] * ny
	bx, by, bz = _turn(vx, vy, vz, libration)
	L = _turn(sinI * te, sinI * tn, cosI, libration)
	lat, lon = np.arcsin(np.clip(by, -1.0, 1.0)), np.arctan2(bx, bz)
	ball = bx * L[0] + by * L[1] + bz * L[2]
	lit = np.clip(ball * 8.0 + 0.5, 0.0, 1.0)  # a crisp but not hard terminator
	lit = lit * lit * (3.0 - 2.0 * lit)
	texture = _moonTexture()
	if texture is not None:
		albedo, relief, reach = texture
		a = _moonSample(albedo, reach, lat, lon)
		# slopes from the height either side, east and north, as km of rise over km of ground
		d = 1.5 * reach / relief.shape[0]
		coslat = np.maximum(np.cos(lat), 0.15)
		slopeE = (_moonSample(relief, reach, lat, lon + d / coslat) - _moonSample(relief, reach, lat, lon - d / coslat)) / (2 * d * MOON_RADIUS_KM) * MOON_RELIEF
		slopeN = (_moonSample(relief, reach, lat + d, lon) - _moonSample(relief, reach, lat - d, lon)) / (2 * d * MOON_RADIUS_KM) * MOON_RELIEF
		sl, cl, so, co = np.sin(lat), np.cos(lat), np.sin(lon), np.cos(lon)
		mx = bx - slopeE * co + slopeN * sl * so
		my = by - slopeN * cl
		mz = bz + slopeE * so + slopeN * sl * co
		local = (mx * L[0] + my * L[1] + mz * L[2]) / np.sqrt(mx * mx + my * my + mz * mz)
		grazing = np.exp(-np.clip(ball, 0.0, 1.0) / 0.25) * vz  # relief shows only where the light skims the ground
		rel = (local - ball) * grazing
	else:
		a, rel = np.full_like(ball, 0.6), 0.0
	face = (MOON_BASE + MOON_CONTRAST * a) * (0.94 + 0.06 * np.sqrt(np.clip(ball, 0.0, 1.0)) + 0.25 * rel)
	dusk = math.exp(-max(math.degrees(alt), 0.0) / 6.0)  # low down the air warms it
	tint = np.array([t + (w - t) * dusk for t, w in zip(MOON_TINT, MOON_DUSK)], dtype=np.float32)
	display = (face * lit * disk)[None] * tint[:, None, None] * fade
	# earthshine: the eye only finds it beside a thin crescent
	shine = max(0.0, 1.0 - phase / 0.4) ** 2 * (0.7 + 0.3 * a) * (1.0 - lit) * disk * fade
	display = display + shine[None] * np.array(EARTHSHINE, dtype=np.float32)[:, None, None]
	light[:, y0:y1, x0:x1] += _untone(display)
	# the same bloom as a planet's, on the moon's scale: a core width of about a third of the disc, light by the lit share
	# (small in light: the tone curve lifts faint light a lot, so this is a halo of a few percent on the screen). It follows
	# the brightness setting only weakly — the disc's own face does not move at all.
	_bloom(light, px, py, R * 0.35, tint / tint.max(), 0.25 * luminosity ** 0.25 * max(phase, 0.08) * fade)


def _stars(size: tuple, scale: float, lat: float, lon: float, when: datetime, limit: float, aberration: float = ABERRATION, crisp: bool = False, view: Optional[tuple] = None, moon: bool = True, dark: float = 1.0, sun: Optional[float] = None, luminosity: float = 1.0, haze: Optional[float] = None) -> QImage:
	w, h = size
	W, H = max(1, round(w * scale)), max(1, round(h * scale))
	light = np.zeros((3, H, W), dtype=np.float32)  # every body's light, in one linear buffer
	cover = np.zeros((1, H, W), dtype=np.float32)  # what is drawn there: the layer's alpha, never its brightness
	radius, camera, altitude = _frame(W, H, view)
	cx, cy = W / 2, H / 2
	margin = 14 * scale
	faintest = min(skymap.FAINTEST, limit + 2.5)
	x, y, mag, bv = skymap.project(lat, lon, when, faintest, camera)
	px, py = cx + x * radius, cy + y * radius
	alt = altitude(x, y)
	seen = mag + _extinct(alt)
	keep = (px >= -margin) & (px <= W + margin) & (py >= -margin) & (py <= H + margin) & (seen <= faintest)
	px, py, mag, bv, seen = px[keep], py[keep], mag[keep], bv[keep], seen[keep]
	bright = mag < BRIGHT
	alt_of = lambda X, Y: altitude((X - cx) / radius, (Y - cy) / radius)
	for X, Y, m, s, c in zip(px[bright], py[bright], mag[bright], seen[bright], bv[bright]):
		# each star fades in over the last magnitude before the limit: as the sky darkens they arrive one by one, brightest first
		_splat(light, cover, X, Y, s, None, float(np.clip(faintest - s, 0.0, 1.0)), scale, aberration=0.0 if crisp else aberration, centre=(cx, cy), bv=c, crisp=crisp)
	faint = ~bright
	fade = np.clip(faintest - seen[faint], 0.0, 1.0)  # the last magnitude before the cut fades out, so there is no edge
	if crisp:  # an illustrator's sky: the fine dust thins out towards the horizon and is a little brighter than the real one
		height = np.clip(alt_of(px[faint], py[faint]) / (math.pi / 2), 0.0, 1.0)
		fade = fade * 1.5 * (0.25 + 0.75 * height ** 0.8)
	amp = _tint(bv[faint], 0.45) * (_faintPeak(seen[faint]) * fade)[:, None]
	_dust(light, px[faint], py[faint], amp.astype(np.float32), 0.42 + 0.22 * scale, cover)
	light *= dark  # the stars go with the daylight; the moon and bright planets below stay (see ``_visible``)
	for X, Y, m, name in skymap.planets(lat, lon, when, camera):
		PX, PY = cx + X * radius, cy + Y * radius
		if -margin <= PX <= W + margin and -margin <= PY <= H + margin:
			alt = float(altitude(X, Y))
			_splat(light, cover, PX, PY, m + float(_extinct(alt)), PLANET_COLORS.get(name, (255, 255, 255)), _visible(m, sun), scale, planet=True, aberration=aberration, centre=(cx, cy))
	# The brightness setting: one multiplier on the light, before the one tone map, so it raises brightness (and, in the
	# skirt, a few pixels of glow) rather than growing every body.
	light *= luminosity
	if moon:
		found = skymap.moon(lat, lon, when, camera)
		if found is not None:
			MX, MY = cx + found['x'] * radius, cy + found['y'] * radius
			if -margin * 4 <= MX <= W + margin * 4 and -margin * 4 <= MY <= H + margin * 4:
				# bigger than true, as a star tracker draws it: about 1% of the width in radius, or half a degree is a handful of pixels
				_moon(light, cover, MX, MY, max(found['radius'] * radius, 0.011 * W), found['phase'], found['toward'], float(10 ** (-0.4 * _extinct(found['alt']) * 0.3)) * _visible(-12.0, sun), found.get('north', (0.0, -1.0)), found.get('libration', (0.0, 0.0)), found['alt'], luminosity)
	# Cloud thins the light from inside, in linear light — the layer is never faded out as a transparency: its alpha is
	# coverage, so an opacity there would veil the ground instead of taking light away.
	cloud = min(1.0, max(0.0, haze)) if haze is not None else 0.0
	if cloud:
		light *= 1.0 - 0.45 * cloud
	return _pack(_tone(light), cover[0])


def _pack(rgb: np.ndarray, alpha: np.ndarray, dither: bool = False) -> QImage:
	"""A premultiplied ARGB image from light (3, H, W) and its coverage (H, W). ``dither`` adds a triangular half-step of
	noise before rounding, so smooth faint gradients do not break into bands."""
	if not dither:
		# No coverage packs to 0 whatever the light is, and a sky is mostly empty: only the covered pixels are worked out.
		H, W = alpha.shape
		covered = np.flatnonzero(alpha.reshape(-1) > 0)
		a = np.clip(alpha.reshape(-1)[covered], 0, 1)
		c = np.minimum(np.clip(rgb.reshape(3, -1)[:, covered], 0, 1), a[None])
		A = np.clip(a * 255 + 0.5, 0, 255).astype(np.uint32)
		C = np.clip(c * 255 + 0.5, 0, 255).astype(np.uint32)
		C = np.minimum(C, A[None])
		packed = np.zeros(H * W, dtype=np.uint32)
		packed[covered] = (A << 24) | (C[0] << 16) | (C[1] << 8) | C[2]
		packed = packed.reshape(H, W)
	else:
		a = np.clip(alpha, 0, 1)
		c = np.minimum(np.clip(rgb, 0, 1), a[None])
		scaleA, scaleC = a * 255, c * 255
		rng = np.random.default_rng(7)
		noise = (rng.random(a.shape, dtype=np.float32) - rng.random(a.shape, dtype=np.float32))
		scaleA = scaleA + noise
		scaleC = scaleC + noise[None]
		scaleC = np.minimum(np.maximum(scaleC, 0), np.maximum(scaleA, 0)[None])
		A = np.clip(scaleA + 0.5, 0, 255).astype(np.uint32)
		C = np.clip(scaleC + 0.5, 0, 255).astype(np.uint32)
		C = np.minimum(C, A[None])
		packed = np.ascontiguousarray((A << 24) | (C[0] << 16) | (C[1] << 8) | C[2])
	image = QImage(packed.data, packed.shape[1], packed.shape[0], packed.shape[1] * 4, QImage.Format.Format_ARGB32_Premultiplied)
	return image.copy()  # own the memory


@lru_cache(maxsize=1)
def _milkyWayMap() -> tuple:
	"""The Milky Way picture as uint8 (H, W, 3) and the table from its pixel values to linear light."""
	image = QImage(str(MILKY_WAY)).convertToFormat(QImage.Format.Format_RGB888)
	width, height, stride = image.width(), image.height(), image.bytesPerLine()
	pixels = np.frombuffer(image.constBits(), dtype=np.uint8, count=stride * height).reshape(height, stride)[:, :width * 3]
	table = MW_STRETCH * np.sinh(np.arange(256, dtype=np.float32) / 255.0 * math.asinh(MW_TOP / MW_STRETCH))
	return pixels.reshape(height, width, 3).copy(), table.astype(np.float32)  # a copy: the QImage owns its bytes


def _sampleMilkyWay(l: np.ndarray, b: np.ndarray) -> np.ndarray:
	"""Linear RGB (3, ...) of the Milky Way at galactic longitude and latitude in degrees (bilinear)."""
	pixels, table = _milkyWayMap()
	height, width = pixels.shape[:2]
	u = (0.5 - ((l + 180.0) % 360.0 - 180.0) / 360.0) * width - 0.5
	v = (MW_LATITUDE - b) / (2 * MW_LATITUDE) * height - 0.5
	v = np.clip(v, 0, height - 1.001)
	i0, j0 = np.floor(u).astype(np.int64), np.floor(v).astype(np.int64)
	fu, fv = (u - i0).astype(np.float32), (v - j0).astype(np.float32)
	i0, i1 = i0 % width, (i0 + 1) % width
	out = np.empty((3,) + l.shape, dtype=np.float32)
	for c in range(3):
		top = table[pixels[j0, i0, c]] * (1 - fu) + table[pixels[j0, i1, c]] * fu
		bottom = table[pixels[j0 + 1, i0, c]] * (1 - fu) + table[pixels[j0 + 1, i1, c]] * fu
		out[c] = top * (1 - fv) + bottom * fv
	return out


#: The photograph is drawn at half strength by default, and softened (see ``_softened``).
PHOTO_GAIN = 0.5


def _softened(light: np.ndarray) -> np.ndarray:
	"""The photograph with its heavy brown dust lanes lifted and its colour calmed: the dark lanes sat as black scars
	across the glow and the brown was the ugliest part. The lanes keep a third of their depth and the colour is half way to
	a cool grey, so the band reads as a soft glow with a little structure."""
	shape = (3,) + (1,) * (light.ndim - 1)
	luma = (light * np.array([0.3, 0.59, 0.11], dtype=np.float32).reshape(shape)).sum(axis=0, keepdims=True)
	cool = luma * np.array([0.82, 0.92, 1.12], dtype=np.float32).reshape(shape)
	calm = 0.5 * light + 0.5 * cool
	floor = 0.4 * float(np.percentile(luma, 95))
	lift = np.maximum(floor - luma, 0.0) * 0.66 * (luma > 0.08 * floor)  # light put back into the lanes (not into empty sky)
	return (calm + lift * np.array([0.82, 0.92, 1.12], dtype=np.float32).reshape(shape)).astype(np.float32)


#: The illustrated Milky Way's colours (linear light): the cool outer haze, the body of the band and the warm bulge.
ILLUSTRATED = {'haze': (0.10, 0.20, 0.55), 'body': (0.42, 0.55, 0.95), 'core': (1.0, 0.72, 0.50)}
#: How bright the illustrated Milky Way is against the stars: a soft wash, never the photograph's glare.
ILLUSTRATED_GAIN = 0.16


def _hash(i: np.ndarray, j: np.ndarray, seed: int) -> np.ndarray:
	"""A stable 0-1 number per lattice point."""
	n = (i.astype(np.int64) * 374761393 + j.astype(np.int64) * 668265263 + seed * 2147483647) & 0xFFFFFFFF
	n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
	return ((n ^ (n >> 16)) & 0xFFFF).astype(np.float32) / 65535.0


def _noise(u: np.ndarray, v: np.ndarray, period: int, seed: int) -> np.ndarray:
	"""Smooth value noise in 0-1, repeating every ``period`` lattice cells along ``u`` (so it wraps round the sky)."""
	i0, j0 = np.floor(u).astype(np.int64), np.floor(v).astype(np.int64)
	fu, fv = (u - i0).astype(np.float32), (v - j0).astype(np.float32)
	fu, fv = fu * fu * (3 - 2 * fu), fv * fv * (3 - 2 * fv)
	a, b = i0 % period, (i0 + 1) % period
	top = _hash(a, j0, seed) * (1 - fu) + _hash(b, j0, seed) * fu
	bottom = _hash(a, j0 + 1, seed) * (1 - fu) + _hash(b, j0 + 1, seed) * fu
	return top * (1 - fv) + bottom * fv


def _fbm(l: np.ndarray, b: np.ndarray, cell: float, octaves: int, seed: int) -> np.ndarray:
	"""Cloudy noise in 0-1 over galactic longitude (wrapping) and latitude, ``cell`` degrees across at its coarsest."""
	total, weight, amp, period = np.zeros(l.shape, dtype=np.float32), 0.0, 1.0, max(1, int(round(360.0 / cell)))
	for octave in range(octaves):
		total += amp * _noise((l % 360.0) / 360.0 * period, b / 360.0 * period, period, seed + octave)
		weight, amp, period = weight + amp, amp * 0.5, period * 2
	return total / weight


def _smooth(x, low, high):
	t = np.clip((x - low) / (high - low), 0.0, 1.0)
	return t * t * (3 - 2 * t)


def _illustratedMilkyWay(l: np.ndarray, b: np.ndarray) -> np.ndarray:
	"""Linear RGB (3, ...) of a made-up Milky Way at galactic longitude and latitude in degrees: a soft band of blue
	haze with a brighter body, clumped by noise and cut by the Great Rift, and a warm bulge. No photograph: it has the
	real one's layout (centre towards Sagittarius, the Rift running up from it, thinner and fainter towards Perseus)
	but is drawn the way an illustration would, as a few stacked, soft-edged layers rather than every faint grain."""
	l = (l + 180.0) % 360.0 - 180.0
	toward = np.exp(-(l / 70.0) ** 2)  # 1 at the centre, near 0 at the anticentre
	wander = (_fbm(l, np.zeros_like(b), 40.0, 2, 3) - 0.5) * 9.0  # the band meanders a few degrees about the plane
	clump = _fbm(l, b, 14.0, 4, 11)
	edge = _fbm(l, b, 7.0, 3, 17)  # ragged edges: the band is wider and narrower in lumps
	height = b - wander + (edge - 0.5) * 7.0
	width = 4.5 + 6.5 * toward
	density = np.exp(-(height / width) ** 2) * (0.30 + 0.70 * toward) * (0.30 + 1.3 * clump ** 1.5)
	# the Great Rift: a long dark lane just off the plane from the centre out to Cygnus, in broken pieces
	lane = b - 1.2 - wander * 0.6 - 0.05 * l + (_fbm(l, b, 10.0, 3, 5) - 0.5) * 4.0
	rift = np.exp(-(lane / (0.9 + 1.4 * toward)) ** 2)
	rift *= _smooth(l, -20.0, 0.0) * (1.0 - _smooth(l, 60.0, 90.0))
	rift *= _smooth(_fbm(l, b, 8.0, 3, 29), 0.30, 0.55)
	density *= 1.0 - 0.9 * rift
	bulge = np.exp(-((l / 13.0) ** 2 + (b / 7.0) ** 2))
	density = density + 0.9 * bulge * (1.0 - 0.6 * rift)
	# layers: the density is cut into soft-edged tiers, so the band reads as a drawing, not a smear
	haze = _smooth(density, 0.03, 0.40)
	body = _smooth(density, 0.30, 0.75)
	core = _smooth(density, 0.75, 1.30)
	mix = lambda c: np.array(c, dtype=np.float32).reshape((3,) + (1,) * l.ndim)
	out = mix(ILLUSTRATED['haze']) * haze[None] * 0.5 + mix(ILLUSTRATED['body']) * body[None] * 0.6 + mix(ILLUSTRATED['core']) * core[None] * 0.7
	return out.astype(np.float32)


def _milkyWay(size: tuple, lat: float, lon: float, when: datetime, strength: float, style: str = 'photo', gain: float = 1.0, view: Optional[tuple] = None) -> QImage:
	"""The Milky Way and the airglow, one pixel per logical pixel (the photograph has no finer detail than that on a
	2x screen; it is drawn smoothly scaled)."""
	w, h = size
	nx, ny = max(8, int(w)), max(8, int(h))
	radius, camera, _ = _frame(nx, ny, view)
	xs = (np.arange(nx, dtype=np.float32) + 0.5 - nx / 2) / radius
	ys = (np.arange(ny, dtype=np.float32) + 0.5 - ny / 2) / radius
	x, y = np.meshgrid(xs, ys)
	l, b, alt = skymap.galacticChart(lat, lon, when, x, y, camera)
	if style == 'illustrated':
		light, gain = _illustratedMilkyWay(l, b), gain * ILLUSTRATED_GAIN
	else:
		light, gain = _softened(_sampleMilkyWay(l, b)), gain * PHOTO_GAIN
	edge = np.clip((MW_LATITUDE - np.abs(b)) / 8.0, 0, 1)  # the picture ends at |b| = 50, where there is nearly nothing left
	air = 10 ** (-0.4 * _extinct(alt)) * np.clip(alt / 0.03, 0, 1)
	light *= (edge * air * strength * MW_GAIN * gain).astype(np.float32)[None]
	r = np.hypot(x, y)
	if camera is None:
		glow = np.clip((r - 0.80) / 0.17, 0, 1) ** 2 * np.clip((1.0 - r) / 0.06, 0, 1) * 0.04 * (alt > 0)
	else:  # the glow of the air along the horizon
		glow = np.clip(1.0 - alt / 0.12, 0, 1) ** 2 * 0.04 * (alt > 0)
	light += _lin(tuple(int(c * 255) for c in AIRGLOW))[:, None, None] * glow[None].astype(np.float32)
	light = _tone(light)
	return _pack(light, light.max(axis=0), dither=True)


class _Done(QObject):
	finished = Signal(object, object)


class _Build(QRunnable):
	def __init__(self, key, args, done: _Done):
		super().__init__()
		self.key, self.args, self.done = key, args, done

	def run(self):
		try:
			import os
			started = time.perf_counter()
			stars, milky = _render(*self.args)
			if os.environ.get('LEVITY_STARS_WHY'):
				print(f'[stars] built {stars.width()}x{stars.height()} in {(time.perf_counter() - started) * 1000:.0f} ms', flush=True)
		except Exception:  # a failed build leaves the old sky up; the next refresh tries again
			stars = milky = None
		self.done.finished.emit(self.key, (stars, milky))


def _render(size, scale, lat, lon, when, limit, strength, aberration=ABERRATION, style='photo', gain=1.0, crisp=False, view=None, moon=True, dark=1.0, sun=None, luminosity=1.0, haze=None):
	return _stars(size, scale, lat, lon, when, limit, aberration, crisp, view, moon, dark, sun, luminosity, haze), (_milkyWay(size, lat, lon, when, strength, style, gain, view) if strength * gain > 0.02 else None)


class StarLayer:
	"""One dashboard's sky: the images, built off-thread when the clock is live, and the pixmap composed from them."""

	def __init__(self, onReady: Optional[Callable[[], None]] = None):
		self._onReady = onReady
		self._built = None  # (key, (stars image, milky way image))
		self._building = None
		self._wanted = None
		self._pixmap: Optional[QPixmap] = None
		self._pixKey = None
		self._fastKey = None
		self._fastPixmap = None
		self._done = _Done()
		self._done.finished.connect(self._finish)

	def limit(self, base: float, elevation: Optional[float], haze: Optional[float], moon: float) -> float:
		"""The faintest magnitude visible now: twilight, cloud and the moon each take faint stars away. Steps of a tenth of a magnitude, so each star arrives on its own (see ``_stars``)."""
		cloud = min(1.0, max(0.0, haze)) if haze is not None else 0.0
		limit = base - 3.5 * (1 - backdrop.twilight(elevation)) - 1.2 * cloud - 0.8 * moon
		return round(max(1.0, limit) * 10) / 10

	def pixmap(self, size: QRectF, scale: float, spec, elevation: Optional[float], haze: Optional[float], occlusion: Optional[QPainterPath] = None) -> Optional[QPixmap]:
		base = backdrop.starLimit(spec)
		if base is None:
			return None
		hidden = tuple(round(v) for v in occlusion.boundingRect().getRect()) + (occlusion.elementCount(),) if occlusion is not None and not occlusion.isEmpty() else None
		fastKey = (round(size.width()), round(size.height()), round(scale * 4), id(spec), elevation, None if haze is None else round(haze, 2), hidden, int(time.time() // 15))
		if self._fastKey == fastKey:
			return self._fastPixmap
		options = backdrop.starOptions(spec)
		lat, lon = _place(options)
		when = _when(options)
		pinned = 'star-time' in options
		bucket = when.timestamp() if pinned else int(when.timestamp() // REFRESH)
		moon = round(skymap.moonlight(lat, lon, when) * 4) / 4
		limit = self.limit(base, elevation, haze, moon)
		# The default sky is the clean one: crisp stars on the ground gradient, no Milky Way. `star-style: realistic` and
		# `milky-way: true` (the photograph) or `milky-way: illustrated` bring back the rest.
		milky = options.get('milky-way')
		style = 'illustrated' if milky == 'illustrated' else 'photo'
		crisp = options.get('star-style', 'crisp') != 'realistic'
		gain = max(0.0, min(4.0, float(options.get('milky-way-gain', 1.0))))
		strength = 0.0 if milky in (None, False) else min(1.0, max(0.0, (limit - 3.5) / 2.0))
		view = _view(options)
		dark = 1.0 if elevation is None else round(backdrop.twilight(elevation), 2)
		sun = round(elevation) if elevation is not None else None
		moonOn = options.get('star-moon', True) not in (False, 'false', 'off')
		luminosity = _luminosity(options)
		scale = max(0.5, min(_maxScale(), round(scale * 4) / 4))
		key = (round(size.width()), round(size.height()), scale, limit, lat, lon, bucket, round(strength, 1), options.get('star-aberration', 1.0), style, gain, crisp, view, moonOn, dark, sun, luminosity, None if haze is None else round(haze, 2))
		aberration = ABERRATION * float(options.get('star-aberration', 1.0))
		args = ((round(size.width()), round(size.height())), scale, lat, lon, when, limit, round(strength, 1), aberration, style, gain, crisp, view, moonOn, dark, sun, luminosity, haze)
		if self._built is None or self._built[0] != key:
			if pinned:
				self._built = (key, _render(*args))
			else:
				self._wanted = (key, args)
				self._start()
		if self._built is not None and self._pixKey != (self._built[0], hidden):
			self._pixmap = self._compose(size, self._built[0][2], self._built[1], occlusion)
			self._pixKey = (self._built[0], hidden)
		self._fastKey, self._fastPixmap = fastKey, self._pixmap
		return self._pixmap

	#: Seconds between two builds of the star picture once there is one. The key moves with every degree of the sun,
	#: every step of twilight and every 0.01 of haze, and each build is a full-resolution numpy render on the pool
	#: (a third of a core, again and again, on lev with no cloud layer, 12-09); stars arriving a minute late go unseen.
	MIN_REBUILD = 90.0
	_lastBuild = 0.0

	def _start(self) -> None:
		if self._building is not None or self._wanted is None:
			return
		if self._built is not None:
			wait = self._lastBuild + self.MIN_REBUILD - time.monotonic()
			if wait > 0:
				if not getattr(self, '_retry', False):
					self._retry = True
					from PySide6.QtCore import QTimer
					QTimer.singleShot(int(wait * 1000) + 50, self._retryStart)
				return
		key, args = self._wanted
		self._building = key
		self._lastBuild = time.monotonic()
		QThreadPool.globalInstance().start(_Build(key, args, self._done))

	def _retryStart(self) -> None:
		self._retry = False
		self._start()

	def _finish(self, key, images) -> None:
		self._building = None
		if images[0] is not None:
			self._built = (key, images)
			self._pixKey = None
			self._fastKey = None
			if self._onReady:
				self._onReady()
		if self._wanted is not None and self._wanted[0] != key:
			self._start()

	@staticmethod
	def _compose(size: QRectF, scale: float, images: tuple, occlusion: Optional[QPainterPath]) -> QPixmap:
		stars, milky = images
		w, h = size.width(), size.height()
		pixmap = QPixmap(stars.width(), stars.height())
		pixmap.setDevicePixelRatio(stars.width() / w if w else scale)
		pixmap.fill(Qt.transparent)
		painter = QPainter(pixmap)
		painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
		target = QRectF(0, 0, w, h)
		if milky is not None:
			painter.drawImage(target, milky)
			painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)  # starlight adds to the glow behind it
		painter.drawImage(target, stars)
		painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
		if occlusion is not None and not occlusion.isEmpty():
			# Cut out what hides the stars (a moon's disc, an item that says `occludes-stars`).
			painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
			painter.setPen(Qt.NoPen)
			painter.setBrush(Qt.black)
			painter.drawPath(occlusion.translated(-size.left(), -size.top()))
		painter.end()
		return pixmap


#: ``[Sky] luminosity`` in config.toml: how bright the stars, planets and moon are drawn. 1 is the plain look and the
#: default; a dashboard's ``star-luminosity`` overrides it. Anything from 0.1 to 20.
DEFAULT_LUMINOSITY = 1.0


def _luminosity(options: dict) -> float:
	value = options.get('star-luminosity')
	if value is None:
		try:
			from LevityDash.lib.config import userConfig
			value = userConfig.get('Sky', 'luminosity', fallback=None)
		except Exception:
			value = None
	try:
		return round(max(0.1, min(20.0, float(value))), 2) if value not in (None, '') else DEFAULT_LUMINOSITY
	except (TypeError, ValueError):
		return DEFAULT_LUMINOSITY


def _maxScale() -> float:
	"""``[Sky] star-max-scale`` (default 3): the most device pixels per scene unit the star picture is built at. A Retina
	window builds 4x the pixels of a 1x one (2.3 s against 0.3 s on lev, 12-09); 1 draws the same stars a little softer."""
	try:
		from LevityDash.lib.config import userConfig
		return max(0.5, min(3.0, float(userConfig.get('Sky', 'star-max-scale', fallback=3.0))))
	except Exception:  # noqa: BLE001
		return 3.0


_UNSET = object()


def _fov(options: dict) -> float:
	try:
		return max(30.0, min(170.0, float(options.get('star-fov', VIEW_FOV))))
	except (TypeError, ValueError):
		return VIEW_FOV


def _view(options: dict) -> Optional[tuple]:
	"""``(azimuth, fov)`` in degrees of the picture, or ``None`` for the whole sky.

	The direction is the dashboard's ``star-view`` (``north``, ``east``, ``south``, ``west``, a bearing or a compass
	point), then its ``facing``, then ``[Sky] facing``, then ``[Display] facing-direction`` in config.toml; unset
	everywhere it faces south across 120 degrees, as it always has. ``star-view: all-sky`` is the dome overhead, and
	``star-fov`` sets the width. `lib/facing.py` holds the order; this reads the sky's two levels and the picture.
	"""
	from LevityDash.lib import facing
	look = options.get('star-view', _UNSET)
	if look is _UNSET:
		# Nothing on the dashboard: the display's direction decides, and south when nobody set one.
		try:
			azimuth = facing.resolveFacing(options, facing.skyFacing(), default=VIEW_AZIMUTH)
		except facing.FacingError as error:
			_skyLog.error(f'{error}; the sky faces south')
			azimuth = VIEW_AZIMUTH
		return round((azimuth if azimuth is not None else VIEW_AZIMUTH) % 360.0, 1), round(_fov(options), 1)
	if look is False or look is None or str(look).casefold() in ('all-sky', 'allsky', 'sky', 'dome', 'zenith'):
		return None
	try:
		azimuth = facing.parseFacing(look, 'star-view')
	except facing.FacingError as error:
		_skyLog.error(f'{error}; the sky faces south')
		azimuth = VIEW_AZIMUTH
	return round((azimuth if azimuth is not None else VIEW_AZIMUTH) % 360.0, 1), round(_fov(options), 1)


def _place(options: dict) -> tuple:
	place = options.get('star-place')
	if isinstance(place, (list, tuple)) and len(place) == 2:
		return float(place[0]), float(place[1])
	from LevityDash.lib.config import userConfig
	return float(userConfig.lat), float(userConfig.lon)


def _when(options: dict) -> datetime:
	pinned = options.get('star-time')
	if pinned:
		when = pinned if isinstance(pinned, datetime) else datetime.fromisoformat(str(pinned))
		return when if when.tzinfo else when.replace(tzinfo=timezone.utc)
	return datetime.now(timezone.utc)
