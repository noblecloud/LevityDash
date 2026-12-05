"""Glass over a white grid (spike, dev only): the card glass on a drawing-board grid, so a bevel shows.

	python glass_grid.py [--out /tmp/glass-grid.png]

Renders with lib/ui/glass.py, the same CPU liquid glass the dashboard cards paint. Three cards: day glass at
depth 0.9, night glass at 0.9 (clear, dispersion 0.7), and day glass at the old 0.35, so the bevel reads.
"""
import argparse
import importlib.util
import pathlib
import sys

import numpy as np
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

HERE = pathlib.Path(__file__).parent

W, H = 1200, 700


def glassFaces():
	"""lib/ui/glass.py by path: importing it through the package would build the app's config first."""
	name = 'glass'
	if name in sys.modules:
		return sys.modules[name]
	spec = importlib.util.spec_from_file_location(name, HERE.parents[0] / 'lib' / 'ui' / 'glass.py')
	module = importlib.util.module_from_spec(spec)
	sys.modules[name] = module  # a dataclass looks its own module up by name
	spec.loader.exec_module(module)
	return module


def grid(width, height):
	"""The drawing-board ground: black, a fine white rule, a brighter one every fifth square."""
	image = np.zeros((height, width, 3), dtype=np.float32)
	image[::30, :, :] = 0.55
	image[:, ::30, :] = 0.55
	image[::150, :, :] = 1.0
	image[:, ::150, :] = 1.0
	return image


def main():
	parser = argparse.ArgumentParser()
	parser.add_argument('--out', default='/tmp/glass-grid.png')
	options = parser.parse_args()
	app = QApplication([])
	faces = glassFaces()
	from dataclasses import replace
	base = faces.decode('liquid')
	ground = grid(W, H)
	out = np.ones((H, W, 4), dtype=np.float32)
	out[:, :, :3] = ground
	out[:, :, 3] = 1.0
	depths = (0.05, 0.10, 0.15, 0.25, 0.35, 0.9)
	cards = tuple(
		(f'depth {depth:g}', 24 + index * 192, 90, 180, 380, 24,
		 replace(base, depth=depth, bend=1.0, dispersion=0.4, tint=(0.16, 0.19, 0.23), tintAmount=0.25, haze=0.0, blur=0.0, shine=0.4))
		for index, depth in enumerate(depths)
	)
	for name, x, y, cw, ch, radius, glass in cards:
		card = faces.render(ground, x, y, cw, ch, radius, glass, True)
		region = out[y:y + ch, x:x + cw]
		alpha = card[:, :, 3:4]
		region[:, :, :3] = card[:, :, :3] * alpha + region[:, :, :3] * (1.0 - alpha)
		region[:, :, 3] = 1.0
	pixels = np.ascontiguousarray((np.clip(out, 0, 1) * 255 + 0.5).astype(np.uint8))
	image = QImage(pixels.data, W, H, W * 4, QImage.Format.Format_RGBA8888).copy()
	image.save(options.out)
	print('wrote', options.out, image.width(), image.height())


if __name__ == '__main__':
	main()
