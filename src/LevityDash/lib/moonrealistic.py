"""The photographic moon (Qt-free, numpy only): `render` turns the phase, the turn of the picture and a few looks into
premultiplied pixels. Texture: `resources/data/moon_realistic.npz` (NASA CGI Moon Kit, see `resources/data/NOTICE.md`).

Shaded as the real moon is: Lommel-Seeliger reflectance with the true local slopes (LOLA), a little Lambert so the
terminator has depth, a soft cut where the sphere turns from the sun, a faint opposition surge near full, and blue
earthshine on the dark side. Light comes from the sun's direction (`phase` and `tilt` say where it is), never from a
fixed corner.

`layout-tool/moon/moon_render.py` in the project files is the standalone twin used by the layout tool; keep them equal.
"""
import math
from dataclasses import dataclass, fields
from functools import lru_cache
from pathlib import Path

import numpy as np

__all__ = ['MoonLook', 'render', 'sprite']

TEXTURE = Path(__file__).resolve().parents[1]/'resources'/'data'/'moon_realistic.npz'


@dataclass(frozen = True)
class MoonLook:
	"""The settings, with their ranges. The names are the ones a `.levity` item writes."""
	brightness: float = 1.0  # 0.5..1.5, gain on the lit face
	contrast: float = 1.0  # 0.5..1.8, stretch of the albedo about 0.8
	warmth: float = 0.0  # -1..1, cool to warm
	softness: float = 1.5  # 0..2, how gradually the surface turns dark at the terminator
	fade: float = 0.7  # 0.2..1.5, how gently the lit face fades into the sky
	earthshine: float = 1.0  # 0..3, blue glow of the dark side (thin phases only)
	detail: float = 1.0  # 0..2, crater relief

	RANGES = {'brightness': (0.5, 1.5), 'contrast': (0.5, 1.8), 'warmth': (-1.0, 1.0), 'softness': (0.0, 2.0),
	          'fade': (0.2, 1.5), 'earthshine': (0.0, 3.0), 'detail': (0.0, 2.0)}

	def clamped(self) -> 'MoonLook':
		return MoonLook(**{f.name: min(max(float(getattr(self, f.name)), self.RANGES[f.name][0]), self.RANGES[f.name][1])
		                   for f in fields(self)})


@lru_cache(maxsize = 1)
def _textures():
	with np.load(TEXTURE) as data:
		scale = float(data['slope_scale'])
		slope = (data['slope'].astype(np.float32) - 128)/127*scale
		return data['color'].astype(np.float32)/255, slope[..., 0], slope[..., 1], math.radians(float(data['reach']))


def _bilinear(img, row, col):
	h, w = img.shape[:2]
	row, col = np.clip(row, 0, h - 1.0001), np.clip(col, 0, w - 1.0001)
	r0, c0 = np.floor(row).astype(int), np.floor(col).astype(int)
	fr, fc = row - r0, col - c0
	if img.ndim == 3:
		fr, fc = fr[..., None], fc[..., None]
	return (img[r0, c0]*(1 - fc) + img[r0, c0 + 1]*fc)*(1 - fr) + (img[r0 + 1, c0]*(1 - fc) + img[r0 + 1, c0 + 1]*fc)*fr


def _sample(img, reach, lat, lon):
	n = img.shape[0]
	rho = np.arccos(np.clip(np.cos(lat)*np.cos(lon), -1, 1))
	bearing = np.arctan2(np.cos(lat)*np.sin(lon), np.sin(lat))
	r = rho/reach*(n/2)
	return _bilinear(img, n/2 - r*np.cos(bearing) - 0.5, n/2 + r*np.sin(bearing) - 0.5)


def _turn(x, y, z, lib):
	b, l = lib
	y1, z1 = y*math.cos(b) + z*math.sin(b), -y*math.sin(b) + z*math.cos(b)
	return x*math.cos(l) + z1*math.sin(l), y1, -x*math.sin(l) + z1*math.cos(l)


def render(radius: float, phase: float, tilt: float = 0.0, look: MoonLook = MoonLook(), lib=(0.0, 0.0), ss: int = 3):
	"""``(face, earth, cover)`` for a disc of ``radius`` pixels in a square of 2*ceil(radius + 2) pixels.

	``phase`` is the sun-moon angle in degrees (0 new, 90 first quarter, 180 full, 270 last quarter); ``tilt`` turns the
	picture clockwise on the screen (0: lit side right when waxing, left when waning, lunar north up). ``face`` is
	premultiplied display RGB (H, W, 3), ``earth`` the dark side's blue glow to add over a dark sky, ``cover`` the disc.
	"""
	look = look.clamped()
	color, slopeE, slopeN, reach = _textures()
	R = float(radius)
	n = int(math.ceil(R + 2))
	S = 2*n
	N = S*ss
	k = (1 - math.cos(math.radians(phase)))/2
	a = math.radians(tilt)
	ca, sa = math.cos(a), math.sin(a)
	rot = lambda x, y: (x*ca - y*sa, x*sa + y*ca)
	toward = rot(1.0 if phase%360 < 180 else -1.0, 0.0)
	north = rot(0.0, -1.0)
	ax = ((np.arange(N, dtype=np.float32) + 0.5)/ss - n)/R
	X, Y = np.meshgrid(ax, ax)
	r2 = X*X + Y*Y
	inside = r2 < 1
	cosI = max(-1.0, min(1.0, 2*k - 1))
	sinI = math.sqrt(1 - cosI*cosI)
	nx, ny = north
	ex, ey = -ny, nx
	vx, vy = X*ex + Y*ey, X*nx + Y*ny
	vz = np.sqrt(np.clip(1 - vx*vx - vy*vy, 0, 1))
	te, tn = toward[0]*ex + toward[1]*ey, toward[0]*nx + toward[1]*ny
	bx, by, bz = _turn(vx, vy, vz, lib)
	L = _turn(sinI*te, sinI*tn, cosI, lib)
	V = _turn(0.0, 0.0, 1.0, lib)
	lat, lon = np.arcsin(np.clip(by, -1, 1)), np.arctan2(bx, bz)
	alb = _sample(color, reach, lat, lon)
	sE = _sample(slopeE, reach, lat, lon)*look.detail
	sN = _sample(slopeN, reach, lat, lon)*look.detail
	sl, cl, so, co = np.sin(lat), np.cos(lat), np.sin(lon), np.cos(lon)
	mx = bx - sE*co + sN*sl*so
	my = by - sN*cl
	mz = bz + sE*so + sN*sl*co
	mn = np.sqrt(mx*mx + my*my + mz*mz)
	mu0 = (mx*L[0] + my*L[1] + mz*L[2])/mn
	mu = np.clip((mx*V[0] + my*V[1] + mz*V[2])/mn, 0.02, 1)
	ball = bx*L[0] + by*L[1] + bz*L[2]
	luma = alb[..., 0]*0.3 + alb[..., 1]*0.55 + alb[..., 2]*0.15
	ref = np.percentile(luma[inside], 92) if inside.any() else 1.0
	aN = luma/max(ref, 1e-3)
	aN = 0.8*(aN/0.8)**look.contrast
	chroma = 1 + (alb/np.maximum(luma, 1e-3)[..., None] - 1)*0.45
	chroma = chroma*np.array([1 + 0.12*look.warmth, 1 + 0.03*look.warmth, 1 - 0.14*look.warmth], np.float32)
	shadow = np.clip(ball*28.0*0.5**(2*look.softness) + 0.35, 0, 1)
	shadow = shadow*shadow*(3 - 2*shadow)
	m0 = np.clip(mu0, 0, 1)
	rad = (0.85*(m0/(m0 + mu)*2.0) + 0.15*m0)*shadow
	surge = 1 + 0.12*math.exp(-math.acos(cosI)/0.15)
	lin = np.clip(aN*0.93*rad*surge*look.brightness, 0, 1.6)[..., None]*chroma
	disp = np.where(inside[..., None], np.clip(lin, 0, 1)**(1/2.2), 0.0)
	sh = 0.055*look.earthshine*max(0.0, 1.0 - k/0.45)**1.6
	ear = (sh*(0.35 + 0.65*np.clip(aN, 0, 1.2))*np.clip(1 - shadow, 0, 1))[..., None]*np.array([0.72, 0.84, 1.0], np.float32)
	cover = np.clip((1 - np.sqrt(r2))*R*ss + 0.5, 0, 1).astype(np.float32)
	down = lambda x: x.reshape(S, ss, S, ss, *x.shape[2:]).mean(axis = (1, 3))
	return down(disp*cover[..., None]), down(ear*cover[..., None]), down(cover)


def sprite(radius: float, phase: float, tilt: float = 0.0, look: MoonLook = MoonLook(), lib=(0.0, 0.0), ss: int = 3) -> np.ndarray:
	"""A straight-alpha RGBA picture (H, W, 4) of uint8 to draw over any sky: the lit part opaque down to ``look.fade``,
	the earthshine a faint translucent blue on the dark side."""
	look = look.clamped()
	face, earth, _ = render(radius, phase, tilt, look, lib, ss)
	lit = np.clip(face.max(-1)/look.fade, 0, 1)
	glow = np.clip(earth.max(-1)/0.35, 0, 1)*0.9
	alpha = np.maximum(lit, glow)
	rgb = (face + earth)/np.maximum(alpha, 1e-4)[..., None]
	return (np.dstack([np.clip(rgb, 0, 1), alpha])*255 + 0.5).astype(np.uint8)
