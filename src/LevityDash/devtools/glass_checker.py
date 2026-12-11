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
	"""glass.py with `from LevityDash.lib import native` answered by lib/native/__init__.py, no package import.
	The stand-in packages are taken out of `sys.modules` again afterwards, so a real LevityDash import (in the same
	test session) still works."""
	names = ('LevityDash', 'LevityDash.lib', 'LevityDash.lib.native', 'glass')
	saved = {name: sys.modules.get(name) for name in names}
	try:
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
	finally:
		for name, module in saved.items():
			if module is None:
				sys.modules.pop(name, None)
			else:
				sys.modules[name] = module
	return glass


def grid(w, h, step=40, major=5, line=2):
	"""A detailed black ground for judging a lens: white rules every `step` (full white every `major`th), fine grey
	rules at a quarter of that, a dotted diagonal field, concentric circles and a ruler's ticks, a greyscale ramp and a
	checker patch, and coordinate numbers on the major rules. Lines are `line` px wide; every size scales with `step`."""
	from PIL import Image, ImageDraw, ImageFont
	g = np.zeros((h, w, 3), np.float32)
	fine = max(1, step // 4)
	thin = max(1, line // 2)
	for k in range(thin):
		g[k::fine, :] = .22
		g[:, k::fine] = .22
	for k in range(line):
		g[k::step, :] = .6
		g[:, k::step] = .6
		g[k::step * major, :] = 1.0
		g[:, k::step * major] = 1.0
	img = Image.fromarray((g * 255 + .5).astype(np.uint8))
	d = ImageDraw.Draw(img)
	ratio = step / 40
	# concentric circles and diagonals from the middle, so curvature and angle both show
	cx, cy = w / 2, h / 2
	for r in range(1, 8):
		rr = r * step * 2.5
		d.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), outline=(120, 170, 255), width=max(1, thin))
	for ang in range(0, 180, 15):
		v = np.array((np.cos(np.radians(ang)), np.sin(np.radians(ang)))) * max(w, h)
		d.line((cx - v[0], cy - v[1], cx + v[0], cy + v[1]), fill=(255, 150, 90), width=max(1, thin))
	# tick ruler along the top and left every `fine`, longer every `step`
	for x in range(0, w, fine):
		d.line((x, 0, x, (14 if x % step == 0 else 7) * ratio), fill=(255, 255, 255), width=thin)
	for y in range(0, h, fine):
		d.line((0, y, (14 if y % step == 0 else 7) * ratio, y), fill=(255, 255, 255), width=thin)
	# greyscale ramp and a checker patch along the bottom
	rx0, ry0, rw, rh = int(step * 2), int(h - step * 2.2), int(step * 10), int(step * .8)
	ramp = np.tile(np.linspace(0, 255, rw, dtype=np.uint8), (rh, 1))
	img.paste(Image.fromarray(ramp).convert('RGB'), (rx0, ry0))
	cs = max(2, int(step // 5))
	for iy in range(int(step * 1.2) // cs):
		for ix in range(int(step * 6) // cs):
			if (ix + iy) % 2 == 0:
				d.rectangle((rx0 + int(step * 11) + ix * cs, ry0 - int(step * .2) + iy * cs,
				             rx0 + int(step * 11) + (ix + 1) * cs - 1, ry0 - int(step * .2) + (iy + 1) * cs - 1), fill=(255, 255, 255))
	# coordinates on the major rules
	try:
		font = ImageFont.load_default(size=max(10, int(11 * ratio)))
	except TypeError:
		font = ImageFont.load_default()
	for x in range(0, w, step * major):
		for y in range(0, h, step * major):
			d.text((x + 4 * ratio, y + 4 * ratio), f'{x // step},{y // step}', fill=(255, 235, 120), font=font)
	return np.asarray(img, np.float32) / 255.0


def main():
	p = argparse.ArgumentParser()
	p.add_argument('--out', default='/tmp/glass-checker.png')
	p.add_argument('--scale', type=int, default=2, help='pixel ratio (the grid and cards scale together)')
	p.add_argument('--bench', action='store_true')
	o = p.parse_args()
	s = o.scale
	glass = load()
	W, H = 1400 * s, 720 * s
	ground = grid(W, H, 40 * s, line=2 * s)
	out = np.ones((H, W, 4), np.float32)
	out[..., :3] = ground
	base = glass.decode('liquid')
	apple = glass.decode({'style': 'liquid', 'look': 'apple'})
	cards = [  # x, y, w, h, radius, glass, squircle; top row `look: apple`, bottom the same with a wider bevel
		(40, 40, 300, 300, 40, apple, True), (380, 40, 440, 300, 60, replace(apple, tint=(.18, .55, .66), tintAmount=.3), True),
		(860, 40, 200, 300, 100, apple, True), (1100, 40, 260, 300, 40, replace(apple, middleDispersion=3.0), True),
		(40, 380, 300, 300, 40, replace(apple, depth=.35), False),
		(380, 380, 440, 300, 60, replace(apple, depth=.25, tint=(.18, .55, .66), tintAmount=.3), True),
		(860, 380, 200, 300, 100, replace(apple, depth=.2), True), (1100, 380, 260, 300, 40, glass.decode('frost'), False),
	]
	total = 0.0
	for x, y, w, h, r, g, sq in cards:
		x, y, w, h, r = (v * s for v in (x, y, w, h, r))
		t = time.perf_counter()
		face = glass.render(ground, x, y, w, h, r, g, sq)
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
		g = (None, None, None, None, None, g[5])
		for label in ('current',):
			t = time.perf_counter()
			for _ in range(5):
				glass.render(ground, x, y, w, h, r, g[5], False)
			print(f'{label}: {(time.perf_counter() - t) / 5 * 1000:.0f} ms per {w}x{h} face')


if __name__ == '__main__':
	main()
