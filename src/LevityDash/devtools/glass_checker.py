"""Liquid glass on a black field with white grid lines, no Qt and no app (standalone demo, dev only).

	python glass_checker.py [--out /tmp/glass-checker.png] [--scale 2] [--bench]

Needs only numpy and Pillow (scipy is optional). Loads lib/native and lib/ui/glass.py by path, so importing
the LevityDash package (config, Qt) never happens. LEVITY_NATIVE=0 forces the numpy path.
"""
import argparse
import importlib.util
import pathlib
import sys
import time
import types
from dataclasses import replace

import numpy as np
from PIL import Image

LIB = pathlib.Path(__file__).parents[1] / 'lib'


def load():
	"""glass.py with `from LevityDash.lib import native` answered by lib/native/__init__.py, no package import."""
	for name in ('LevityDash', 'LevityDash.lib'):
		sys.modules[name] = types.ModuleType(name)
		sys.modules[name].__path__ = []
	spec = importlib.util.spec_from_file_location('LevityDash.lib.native', LIB / 'native' / '__init__.py')
	native = importlib.util.module_from_spec(spec)
	sys.modules['LevityDash.lib.native'] = native
	spec.loader.exec_module(native)
	sys.modules['LevityDash.lib'].native = native
	spec = importlib.util.spec_from_file_location('glass', LIB / 'ui' / 'glass.py')
	glass = importlib.util.module_from_spec(spec)
	sys.modules['glass'] = glass
	spec.loader.exec_module(glass)
	return glass


def grid(w, h, step=40, major=5, line=2):
	"""Black ground, white lines `line` px wide every `step` (grey 60%), full white every `major`th."""
	g = np.zeros((h, w, 3), np.float32)
	for k in range(line):
		g[k::step, :] = .6
		g[:, k::step] = .6
		g[k::step * major, :] = 1.0
		g[:, k::step * major] = 1.0
	return g


def main():
	p = argparse.ArgumentParser()
	p.add_argument('--out', default='/tmp/glass-checker.png')
	p.add_argument('--scale', type=int, default=2, help='pixel ratio (the grid and cards scale together)')
	p.add_argument('--bench', action='store_true')
	o = p.parse_args()
	s = o.scale
	glass = load()
	W, H = 1400 * s, 760 * s
	ground = grid(W, H, 40 * s, line=2 * s)
	out = np.ones((H, W, 4), np.float32)
	out[..., :3] = ground
	base = glass.decode('liquid')
	day = replace(base, depth=.35, tint=(.9, .95, 1.0), tintAmount=.12, haze=.25, blur=.003)
	clear = replace(base, depth=.35, tintAmount=0, haze=0, blur=0, dispersion=.7, shine=.6)
	deep = replace(base, depth=.9, bend=1.0, tintAmount=0, haze=0, blur=0, dispersion=.7)
	teal = replace(base, depth=.35, tint=(.18, .55, .66), tintAmount=.35, haze=.15, blur=.003)
	frost = glass.decode('frost')
	cards = [  # x, y, w, h, radius, glass, label
		(40, 40, 300, 300, 40, clear), (380, 40, 300, 300, 40, deep), (720, 40, 300, 300, 40, day),
		(1060, 40, 300, 300, 40, frost),
		(40, 380, 500, 340, 60, teal), (580, 380, 340, 340, 170, clear), (960, 380, 400, 340, 30, day),
	]
	total = 0.0
	for x, y, w, h, r, g in cards:
		x, y, w, h, r = (v * s for v in (x, y, w, h, r))
		t = time.perf_counter()
		face = glass.render(ground, x, y, w, h, r, g, False)
		total += time.perf_counter() - t
		a = face[..., 3:4]
		reg = out[y:y + h, x:x + w, :3]
		reg[:] = face[..., :3] * a + reg * (1 - a)
	img = Image.fromarray((np.clip(out[..., :3], 0, 1) * 255 + .5).astype(np.uint8), 'RGB')
	img.save(o.out)  # full-colour RGB PNG, never quantized
	print(f'wrote {o.out} {W}x{H}; {len(cards)} cards in {total * 1000:.0f} ms; native={glass.native.__name__}')
	if o.bench:
		g = cards[0]
		x, y, w, h, r = (v * s for v in g[:5])
		for label in ('current',):
			t = time.perf_counter()
			for _ in range(5):
				glass.render(ground, x, y, w, h, r, g[5], False)
			print(f'{label}: {(time.perf_counter() - t) / 5 * 1000:.0f} ms per {w}x{h} face')


if __name__ == '__main__':
	main()
