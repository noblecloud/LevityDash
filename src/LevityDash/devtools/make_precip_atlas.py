"""Bakes glass_quick/precip_atlas.png, the shapes the precipitation shader (glass_quick/shaders/precip.frag) reads.

  python src/LevityDash/devtools/make_precip_atlas.py

1024 x 512 px, opaque (a texture with alpha is premultiplied on upload, which would eat the other channels). Red is thirty-two
snow flakes, 128 px each, eight to a row, one kind of snow a row:

  0  fat clumps: many crystals stuck together, thick in the middle, ragged at the edge
  1  loose clumps: fewer, barely holding on, sky between them
  2  tufts: long, torn or folded clumps
  3  the small kinds: five pellets (graupel) and three little knots

No stars, plates or other textbook snowflakes: falling snow seen from a window is clumps.

Each has an empty rim, so a smaller mipmap never bleeds one into the next and a flake can turn in its cell. Blue is how thick
the flake is there (the shader lights its relief from that). Green is smooth noise (gusts, sheets of rain, the unevenness of the
veil), read mirrored so it has no seam.
"""
import math
from pathlib import Path

import numpy as np

SIZE, CELL = (1024, 512), 128
OVER = 4                 # drawn this many times larger, then averaged down
REACH = 0.46             # of a cell, from its middle: as far as anything is drawn


def _canvas():
	from PySide6.QtGui import QImage, QPainter

	image = QImage(CELL * OVER, CELL * OVER, QImage.Format.Format_ARGB32_Premultiplied)
	image.fill(0)
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	painter.translate(image.width() / 2, image.height() / 2)
	painter.scale(image.width(), image.width())
	return image, painter


def _alpha(image) -> np.ndarray:
	n = image.width()
	return np.frombuffer(image.constBits(), np.uint8).reshape(n, n, 4)[..., 3].astype(np.float32) / 255


def _pen(width: float, strength: float = 1.0):
	from PySide6.QtCore import Qt
	from PySide6.QtGui import QColor, QPen

	return QPen(QColor(255, 255, 255, round(255 * strength)), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)


def _sprig(painter, rng, radius: float, weight: float) -> None:
	"""A broken bit of crystal: a few crooked barbs. In a clump nothing is left whole, so no star or plate is ever drawn."""
	from PySide6.QtCore import QLineF

	for i in range(int(rng.integers(3, 6))):
		painter.save()
		painter.rotate(rng.uniform(0, 360))
		l = radius * rng.uniform(0.45, 1.0)
		painter.setPen(_pen(weight * rng.uniform(0.8, 1.5), rng.uniform(0.6, 1.0)))
		painter.drawLine(QLineF(0, 0, l, 0))
		for t in rng.uniform(0.3, 0.95, int(rng.integers(1, 4))):
			b = radius * rng.uniform(0.15, 0.4)
			lean = math.radians(rng.uniform(35, 80)) * rng.choice((-1, 1))
			painter.drawLine(QLineF(l * t, 0, l * t + b * math.cos(lean), b * math.sin(lean)))
		painter.restore()


def _clump(painter, rng, lobes: int, spread: float, stretch: float, count: int, size: tuple[float, float], weight: float) -> None:
	"""Sprigs caught in each other around a few off-centre lumps, so the outline is ragged and never a disc."""
	lean = rng.uniform(0, 360)
	centres = [(rng.normal(0, spread * 0.55), rng.normal(0, spread * 0.55 * stretch)) for _ in range(lobes)]
	mx, my = (sum(c[k] for c in centres) / lobes for k in (0, 1))
	for i in range(count):
		cx, cy = centres[i % lobes]
		painter.save()
		painter.rotate(lean)
		painter.translate(cx - mx + rng.normal(0, spread * 0.30), cy - my + rng.normal(0, spread * 0.30 * stretch))
		_sprig(painter, rng, rng.uniform(*size), weight)
		painter.restore()


def _blurred(a: np.ndarray, sigma: float) -> np.ndarray:
	n = a.shape[0]
	f = np.fft.fftfreq(n)
	g = np.exp(-2 * (math.pi * sigma) ** 2 * (f[:, None] ** 2 + f[None, :] ** 2))
	return np.fft.ifft2(np.fft.fft2(a) * g).real.astype(np.float32)


def _grid():
	n = CELL * OVER
	y, x = (np.mgrid[0:n, 0:n].astype(np.float32) + 0.5) / n - 0.5
	return x, y


def _pellet(rng) -> tuple[np.ndarray, np.ndarray]:
	"""Graupel: a crystal frosted over until only a lumpy ball is left."""
	x, y = _grid()
	n = x.shape[0]
	lumps = _blurred(rng.normal(size=(n, n)), n / 34)
	lumps /= lumps.std()
	angle = np.arctan2(y, x)
	edge = 0.36 + sum(rng.normal(0, 0.009) * np.cos(k * angle + rng.uniform(0, 6.28)) for k in range(2, 7))
	inside = edge - np.hypot(x, y) + 0.010 * lumps
	cover = np.clip(inside / 0.05, 0, 1)
	thick = np.sqrt(np.clip(inside / 0.36, 0, 1)) * (0.86 + 0.10 * lumps)
	return cover, np.clip(thick, 0, 1)


def flake(rng: np.random.Generator, row: int, col: int) -> tuple[np.ndarray, np.ndarray]:
	"""(how much of the sky it covers, how thick it is), each CELL square."""
	if row == 3 and col < 5:
		cover, thick = _pellet(rng)
	else:
		image, painter = _canvas()
		if row == 0:
			_clump(painter, rng, int(rng.integers(3, 6)), 0.24, rng.uniform(0.7, 1.0), int(rng.integers(34, 46)), (0.07, 0.15), 0.013)
		elif row == 1:
			_clump(painter, rng, int(rng.integers(3, 5)), 0.21, rng.uniform(0.65, 1.0), int(rng.integers(18, 26)), (0.08, 0.17), 0.012)
		elif row == 2:
			_clump(painter, rng, int(rng.integers(2, 5)), 0.25, rng.uniform(0.3, 0.5), int(rng.integers(22, 32)), (0.07, 0.15), 0.012)
		else:
			_clump(painter, rng, 1, 0.20, 1.0, int(rng.integers(6, 10)), (0.12, 0.22), 0.020)
		painter.end()
		cover = _alpha(image)
		n = cover.shape[0]
		# the fluff: crystals too small to draw, filling in between
		wide, gain, dense = ((n / 30, 1.7, 0.94), (n / 34, 1.6, 0.80), (n / 34, 1.6, 0.86), (n / 30, 1.3, 0.80))[row]
		ragged = _blurred(rng.normal(size=(n, n)), n / 45)
		fill = np.clip(_blurred(cover, wide) * gain * (1 + 0.22 * ragged / ragged.std()) - 0.10, 0, 1)
		cover = 1 - (1 - cover) * (1 - fill * dense)
		thick = 0.20 * cover + 0.62 * _blurred(cover, n / 22)
		# lumps on the lumps, so that a big flake close by is not smooth
		for size, much in ((n / 34, 0.06), (n / 75, 0.03)):
			lumps = _blurred(rng.normal(size=(n, n)), size)
			thick = thick * (1 + much * lumps / lumps.std())
		thick = np.clip(thick, 0, 1)
	x, y = _grid()
	cover = cover * np.clip((0.485 - np.hypot(x, y)) / 0.03, 0, 1)

	def small(a):
		return np.clip(a, 0, 1).reshape(CELL, OVER, CELL, OVER).mean((1, 3))
	return small(cover), small(thick)


def smoothNoise(rng: np.random.Generator) -> np.ndarray:
	w, h = SIZE
	fy = np.fft.fftfreq(h)[:, None] * h
	fx = np.fft.fftfreq(w)[None, :] * w
	spectrum = np.fft.fft2(rng.normal(size=(h, w))) * np.exp(-(fx ** 2 + (fy * 2.0) ** 2) / (2 * 4.0 ** 2))
	n = np.fft.ifft2(spectrum).real
	return np.clip(0.5 + n / (4.2 * n.std()), 0, 1)


def atlas(seed: int = 11) -> np.ndarray:
	rng = np.random.default_rng(seed)
	w, h = SIZE
	out = np.zeros((h, w, 3), np.float32)
	for row in range(h // CELL):
		for col in range(w // CELL):
			at = np.s_[row * CELL:(row + 1) * CELL, col * CELL:(col + 1) * CELL]
			out[at + (0,)], out[at + (2,)] = flake(rng, row, col)
	out[..., 1] = smoothNoise(rng)
	return (out * 255 + 0.5).astype(np.uint8)


if __name__ == '__main__':
	import os

	os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
	from PySide6.QtGui import QGuiApplication, QImage

	app = QGuiApplication([])
	px = np.ascontiguousarray(atlas())
	path = Path(__file__).resolve().parent / 'glass_quick' / 'precip_atlas.png'
	QImage(px.data, SIZE[0], SIZE[1], SIZE[0] * 3, QImage.Format.Format_RGB888).copy().save(str(path), 'PNG', 0)
	print(path, path.stat().st_size, 'bytes')
