"""Bake ``resources/data/moon.npz``, the moon the sky draws (``lib/ui/colors/starsky.py`` ``_moon``).

Sources (NASA, public domain; https://svs.gsfc.nasa.gov/4720, CGI Moon Kit, LRO/LROC and LRO/LOLA):

	lroc_color_2k.jpg   colour mosaic, simple cylindrical, 2048x1024
	ldem_4.tif          LOLA elevation in km, 4 pixels a degree

Both are reprojected to an azimuthal-equidistant picture centred on the sub-Earth point (selenographic 0, 0) reaching
``REACH`` degrees out, so everything Earth can see, libration included, has even resolution and there is no pinch at
the poles. The albedo is made an illustration: speckle smoothed away with an edge-keeping median, then an S-curve that
parts maria from highlands into two clean families. The height keeps only the middle scales (big craters and ridges,
not every pock mark nor the tilt of a whole basin), which is all the terminator needs.

	python src/LevityDash/devtools/make_moon_texture.py lroc_color_2k.jpg ldem_4.tif
"""
import math
import sys
from pathlib import Path

import numpy as np
import scipy.ndimage as ndi
from PIL import Image

REACH = 105.0
WORK, SIZE = 1024, 512
OUT = Path(__file__).resolve().parents[1] / 'resources' / 'data' / 'moon.npz'


def azimuthal(equirect: np.ndarray, n: int) -> np.ndarray:
	height, width = equirect.shape
	y, x = np.mgrid[0:n, 0:n].astype(np.float64)
	X, Y = (x + 0.5) / n * 2 - 1, 1 - (y + 0.5) / n * 2
	rho, az = np.hypot(X, Y) * math.radians(REACH), np.arctan2(X, Y)
	lat = np.arcsin(np.sin(rho) * np.cos(az))
	lon = np.arctan2(np.sin(az) * np.sin(rho), np.cos(rho))
	u, v = (lon / (2 * math.pi) + 0.5) * width - 0.5, (0.5 - lat / math.pi) * height - 0.5
	return ndi.map_coordinates(equirect, [v, u], order=1, mode='grid-wrap').astype(np.float32)


def main(colour: str, elevation: str) -> None:
	albedo = azimuthal(np.asarray(Image.open(colour).convert('L'), dtype=np.float32) / 255, WORK)
	albedo = ndi.median_filter(ndi.gaussian_filter(albedo, 1.5), size=7)
	lo, hi = np.percentile(albedo, [2, 99])
	n = np.clip((albedo - lo) / (hi - lo), 0, 1)
	albedo = 0.75 / (1 + np.exp(-(n - 0.42) / 0.05)) + 0.25 * n
	height = azimuthal(np.asarray(Image.open(elevation), dtype=np.float32), WORK)
	height = ndi.gaussian_filter(height, 4) - ndi.gaussian_filter(height, 25)
	shrink = lambda a: np.asarray(Image.fromarray(a.astype(np.float32)).resize((SIZE, SIZE), Image.Resampling.BOX))
	np.savez_compressed(OUT, albedo=np.round(np.clip(shrink(albedo), 0, 1) * 255).astype(np.uint8), height=shrink(height).astype(np.float16), reach=np.float32(REACH))
	print(OUT, OUT.stat().st_size, 'bytes')


if __name__ == '__main__':
	main(*sys.argv[1:3])
