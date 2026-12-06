"""The maps inside the glass (spike, dev only): every intermediate the liquid face computes, as a montage.

	python glass_maps.py [--out /tmp/glass-maps.png]

A card is rendered over a white grid and the pieces are shown: the ground it reads, the bevel band (where the
bend is), how far the rim pulls, the three colour samples (each at its own magnification), and the finished face.
"""
import argparse
import importlib.util
import pathlib
import sys

import numpy as np
from PySide6.QtGui import QImage, QPainter, QColor, QFont
from PySide6.QtWidgets import QApplication

HERE = pathlib.Path(__file__).parent


def glassFaces():
	name = 'glass'
	if name in sys.modules:
		return sys.modules[name]
	spec = importlib.util.spec_from_file_location(name, HERE.parents[0] / 'lib' / 'ui' / 'glass.py')
	module = importlib.util.module_from_spec(spec)
	sys.modules[name] = module
	spec.loader.exec_module(module)
	return module


def grid(width, height):
	image = np.zeros((height, width, 3), dtype=np.float32)
	image[::24, :, :] = 0.7
	image[:, ::24, :] = 0.7
	image[::120, :, :] = 1.0
	image[:, ::120, :] = 1.0
	return image


def to_image(values, label_height=0):
	"""An (h, w) or (h, w, 3) float map as a QImage, grey or colour."""
	if values.ndim == 2:
		values = np.repeat(values[..., None], 3, axis=-1)
	pixels = np.ascontiguousarray((np.clip(values, 0, 1) * 255 + .5).astype(np.uint8))
	h, w = pixels.shape[:2]
	return QImage(pixels.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()


def main():
	parser = argparse.ArgumentParser()
	parser.add_argument('--out', default='/tmp/glass-maps.png')
	options = parser.parse_args()
	app = QApplication([])
	faces = glassFaces()
	from dataclasses import replace
	base = faces.decode('liquid')
	W, H = 1000, 1080
	ground = grid(W, H)
	maps = {}
	glass = replace(base, depth=0.2, bend=1.0, dispersion=0.7, tint=(0.42, 0.47, 0.52), tintAmount=0.9, haze=0.6)
	x, y, w, h, radius = 60, 70, 560, 420, 36
	faces.render(ground, x, y, w, h, radius, glass, True, collect=maps)
	face = maps['face'][:h, :w]
	mask = maps['mask'][:h, :w]
	tiles = [
		('the ground it reads', maps['big']),
		('bevel: 0 at the rim, 1 flat', maps['bevel']),
		('how far the rim pulls', maps['pull'] / max(1e-6, maps['pull'].max())),
		('UV red (x=U, y=V)', maps['uv_red']),
		('UV green', maps['uv_green']),
		('UV blue', maps['uv_blue']),
		('red sample', maps['red']),
		('green sample', maps['green']),
		('blue sample', maps['blue']),
	]
	out = QImage(W, H, QImage.Format.Format_RGB888)
	out.fill(QColor('#111318'))
	painter = QPainter(out)
	painter.setPen(QColor('#dfe3ea'))
	font = QFont('Helvetica', 12)
	painter.setFont(font)
	# The input picture on the left, then the card's pieces on the right in a 2 x 3 grid.
	big = to_image(maps['big'])
	big = big.scaled(420, int(420 * big.height() / big.width()))
	painter.drawImage(40, 50, big)
	painter.drawText(40, 30, 'the ground it reads')
	card_colour = np.zeros((h, w, 3), np.float32)
	card_colour[:] = 0.08
	card_colour = card_colour * (1 - mask[..., :1]) + np.clip(face, 0, 1) * mask[..., :1]
	card = to_image(card_colour)
	card = card.scaled(300, int(300 * card.height() / card.width()))
	painter.drawImage(500, 50, card)
	painter.drawText(500, 30, 'finished face')
	slot = 0
	for label, values in tiles[1:]:
		image = to_image(values)
		image = image.scaled(260, 190)
		col, row = slot % 3, slot // 3
		px, py = 40 + col * 300, 300 + row * 230
		painter.drawImage(px, py, image)
		painter.drawText(px, py - 8, label)
		slot += 1
	painter.end()
	out.save(options.out)
	print('wrote', options.out)


if __name__ == '__main__':
	main()
