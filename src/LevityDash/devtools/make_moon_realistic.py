"""Bake ``resources/data/moon_realistic.npz``, the photographic moon of ``lib/moonrealistic.py`` (``look: realistic``).

Needs numpy, scipy, Pillow and two files of NASA's CGI Moon Kit (https://svs.gsfc.nasa.gov/4720) in one folder:
``lroc_color_16bit_srgb_4k.tif`` and ``ldem_16_uint.tif`` (elevation in units of 0.5 m).
``python make_moon_realistic.py DOWNLOAD_DIR [OUT.npz]``

The result is a 512 px azimuthal-equidistant picture about the sub-Earth point, 105 degrees out: ``color`` (RGB bytes)
and ``slope`` (east and north slope, rise over run, as ``128 + s / slope_scale * 127``).
"""
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage as ndi

Image.MAX_IMAGE_PIXELS = None
N, REACH, SLOPE_SCALE = 512, 105.0, 0.2
OUT = Path(__file__).resolve().parents[1] / 'resources' / 'data' / 'moon_realistic.npz'


def bake(folder: Path) -> tuple[np.ndarray, np.ndarray]:
	col = np.asarray(Image.open(folder/'lroc_color_16bit_srgb_4k.tif').convert('RGB'), dtype=np.float32)/255
	height = np.asarray(Image.open(folder/'ldem_16_uint.tif'), dtype=np.float32)*0.5  # metres
	col = np.stack([ndi.gaussian_filter(col[..., i], 1.6, mode=('nearest', 'wrap')) for i in range(3)], -1)
	height = ndi.gaussian_filter(height, 3.0, mode=('nearest', 'wrap'))
	radius = 1737400.0
	h, w = height.shape
	lat = (0.5 - (np.arange(h) + .5)/h)*math.pi
	slopeN = -np.gradient(height, axis=0)/(math.pi/h)/radius
	slopeE = np.gradient(height, axis=1)/(2*math.pi/w)/(radius*np.maximum(np.cos(lat), 0.12)[:, None])
	y, x = np.mgrid[0:N, 0:N].astype(np.float64)
	X, Y = (x + .5)/N*2 - 1, 1 - (y + .5)/N*2
	rho, az = np.hypot(X, Y)*math.radians(REACH), np.arctan2(X, Y)
	la = np.arcsin(np.sin(rho)*np.cos(az))
	lo = np.arctan2(np.sin(az)*np.sin(rho), np.cos(rho))

	def sample(img, channel=None):
		hh, ww = img.shape[:2]
		v, u = (0.5 - la/math.pi)*hh - .5, (lo/(2*math.pi) + .5)*ww - .5
		return ndi.map_coordinates(img if channel is None else img[..., channel], [v, u], order=1, mode='grid-wrap')

	rgb = np.stack([sample(col, i) for i in range(3)], -1)
	encode = lambda s: np.clip(128 + s/SLOPE_SCALE*127, 0, 255).astype(np.uint8)
	return (np.clip(rgb, 0, 1)*255 + .5).astype(np.uint8), np.stack([encode(sample(slopeE)), encode(sample(slopeN))], -1)


if __name__ == '__main__':
	color, slope = bake(Path(sys.argv[1]))
	out = Path(sys.argv[2]) if len(sys.argv) > 2 else OUT
	np.savez_compressed(out, color=color, slope=slope, reach=REACH, slope_scale=SLOPE_SCALE)
	print('wrote', out)
