"""Bakes glass_quick/precip_atlas.png, the shapes the precipitation shader (glass_quick/shaders/precip.frag) reads.

  python src/LevityDash/devtools/make_precip_atlas.py

512 x 128 px, opaque (a texture with alpha is premultiplied on upload, which would eat the other channels):
red is sixteen snow flakes, 64 px each in two rows of eight, soft irregular clumps with an empty rim so a smaller
mipmap never bleeds one into the next; green is smooth noise (gusts, sheets of rain, the unevenness of the veil), read
mirrored so it has no seam.
"""
from pathlib import Path

import numpy as np

SIZE, CELL = (512, 128), 64


def flake(rng: np.random.Generator) -> np.ndarray:
	"""A few overlapping soft grains: no two flakes the same, none of them round or an icon."""
	y, x = (np.mgrid[0:CELL, 0:CELL].astype(np.float32) + 0.5) / CELL - 0.5
	a = np.zeros_like(x)
	for i in range(int(rng.integers(5, 10))):
		angle, far = rng.uniform(0, 6.2832), (0.0 if i == 0 else rng.uniform(0.05, 0.22))
		sigma = rng.uniform(0.06, 0.12) if i else 0.13
		grain = np.exp(-((x - far * np.cos(angle)) ** 2 + (y - far * np.sin(angle)) ** 2) / (2 * sigma * sigma))
		a = 1 - (1 - a) * (1 - grain * rng.uniform(0.5, 0.95))
	a *= np.clip((0.45 - np.hypot(x, y)) / 0.12, 0, 1)
	return np.clip(a / a.max(), 0, 1)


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
			out[row * CELL:(row + 1) * CELL, col * CELL:(col + 1) * CELL, 0] = flake(rng)
	out[..., 1] = smoothNoise(rng)
	return (out * 255 + 0.5).astype(np.uint8)


if __name__ == '__main__':
	from PySide6.QtGui import QImage

	px = np.ascontiguousarray(atlas())
	path = Path(__file__).resolve().parent / 'glass_quick' / 'precip_atlas.png'
	QImage(px.data, SIZE[0], SIZE[1], SIZE[0] * 3, QImage.Format.Format_RGB888).copy().save(str(path), 'PNG', 0)
	print(path, path.stat().st_size, 'bytes')
