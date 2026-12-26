"""Dev: put etched and slab glass between the ground and the content of the home board (phase 2 of 2).

Reads the layers `frosted_layers.py` wrote, draws the slabs with Borosilicate (the `frost` style with `etched` and `slab`,
branch feat/frosted-slab) and lays each card's content on the face of its slab. Run with an interpreter that has PySide6,
numpy and Borosilicate on its path, e.g.

  PYTHONPATH=~/Code/borosilicate-worktrees/bs-frosted-slab/src ~/glass-playground/.venv/bin/python \
      src/LevityDash/devtools/frosted_compose.py LAYERS_DIR OUT.png [--tilt 6 -5] [--scale 1]

The slab rectangles (in 1920 x 1080 board units) are the glass cards the dashboard already has, plus `TOP_SLABS`, which stand
behind the clock, the reading, the sun and the graphs. The light follows the sun (`layout.json`, from `lib/light.py`).
"""
import argparse
import json
import math
import os
import sys
from dataclasses import replace
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter, QTransform
from PySide6.QtWidgets import QApplication

import borosilicate as pyrex

# board units (1920 x 1080), x y w h; kept off the edges so the slab's shadow has room
TOP_SLABS = [
	(24, 12, 722, 278),    # clock, date, moon
	(754, 12, 538, 278),   # outside now
	(1300, 12, 596, 278),  # daylight, sunrise, sunset
	(14, 302, 1360, 404),  # the week graph
	(1386, 302, 520, 404),  # bedroom and terrarium
]
RADIUS = 28


def stackedShadows(ground: QImage, rects, strength: float, toward) -> QImage:
	"""Three soft shadows under every slab, each larger, fainter and further from the light than the last, burnt into the ground."""
	import numpy as np
	from scipy.ndimage import gaussian_filter
	img = ground.convertToFormat(QImage.Format.Format_RGBA8888)
	h, w = img.height(), img.width()
	arr = np.frombuffer(img.constBits(), np.uint8).reshape(h, img.bytesPerLine() // 4, 4)[:, :w, :3].astype(np.float32)
	dark = np.zeros((h, w), np.float32)
	for lift, blur, alpha in ((4, 4, .30), (14, 14, .22), (34, 34, .16)):
		m = np.zeros((h, w), np.float32)
		ox, oy = -toward[0] * lift * .6, -toward[1] * lift * .6 + lift * .4
		for x, y, rw, rh in rects:
			m[max(0, int(y + oy)):min(h, int(y + oy + rh)), max(0, int(x + ox)):min(w, int(x + ox + rw))] = 1
		dark = 1 - (1 - dark) * (1 - gaussian_filter(m, blur) * alpha * strength)
	arr = arr * (1 - dark)[..., None]
	out = np.dstack([arr, np.full((h, w, 1), 255, np.float32)]).clip(0, 255).astype(np.uint8)
	return QImage(out.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


def main() -> int:
	p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	p.add_argument('layers')
	p.add_argument('out')
	p.add_argument('--tilt', type=float, nargs=2, default=(6.0, -5.0), metavar=('X', 'Y'))
	p.add_argument('--scale', type=float, default=1.0, help='output pixels per board unit')
	p.add_argument('--distance', type=float, default=None, help='eye distance of the slabs; larger is flatter')
	p.add_argument('--lamp', type=float, default=0.0)
	p.add_argument('--haze', type=float, default=None)
	p.add_argument('--tint-amount', type=float, default=0.12)
	p.add_argument('--tint', default='#dfe8f5')
	p.add_argument('--spread', type=float, default=None)
	p.add_argument('--white', type=float, default=None)
	p.add_argument('--thickness', type=float, default=None)
	p.add_argument('--lamp-at', type=float, nargs=2, default=None)
	p.add_argument('--shadows', type=float, default=1.0, help='strength of the stacked shadows laid on the ground (0 off)')
	p.add_argument('--no-content', action='store_true')
	args = p.parse_args()

	app = QApplication.instance() or QApplication(sys.argv[:1])
	layers = Path(args.layers)
	meta = json.loads((layers / 'layout.json').read_text())
	W, H = meta['size']
	ground = QImage(str(layers / 'ground.png')).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
	content = QImage(str(layers / 'content.png'))
	if ground.size() != content.size():
		raise SystemExit('ground and content differ in size')

	rects = [(c['x'], c['y'], c['w'], c['h']) for c in meta['cards'] if c['x'] + c['w'] / 2 > 0 and c['x'] + c['w'] / 2 < W]
	kept = []   # a switch can hold hidden cards that sit on a shown one: keep the first of any pair that overlaps
	for r in rects:
		if all(min(r[0] + r[2], k[0] + k[2]) - max(r[0], k[0]) < .3 * r[2] or min(r[1] + r[3], k[1] + k[3]) - max(r[1], k[1]) < .3 * r[3] for k in kept):
			kept.append(r)
	rects = TOP_SLABS + sorted(kept)

	light = meta['light']
	lean = light['lean']
	n = math.hypot(*lean) or 1.0
	toward = (-lean[0] / n, -lean[1] / n)         # screen direction toward the light, y down
	tint = tuple(light['tint'])
	spec = {'style': 'frost', 'etched': {}, 'slab': {}, 'color': '#%02x%02x%02x' % tuple(round(255 * c) for c in tint),
	        'tint': args.tint, 'tint-amount': args.tint_amount, 'light': toward}
	spec['etched'] = {k: v for k, v in (('haze', args.haze), ('spread', args.spread), ('white', args.white)) if v is not None}
	glass = pyrex.decode(spec)

	if args.shadows > 0:
		ground = stackedShadows(ground, rects, args.shadows, toward)
	view = pyrex.GlassView(ground, interactive=False, use_gpu=False)
	view.resize(W, H)
	cx, cy = W / 2, H / 2
	extra = {k: v for k, v in (('distance', args.distance), ('thickness', args.thickness)) if v}
	if args.lamp_at:
		extra['lampAt'] = tuple(args.lamp_at)
	slabs = pyrex.slabWall(rects, replace(glass.slab, tilt=tuple(args.tilt), **extra), about=(cx, cy))
	panes = []
	for rect, slab in zip(rects, slabs):
		style = replace(glass, slab=replace(slab, lamp=args.lamp) if args.lamp else slab)
		panes.append(view.addPane(QRectF(*rect), style, radius=RADIUS, squircle=False))
	view.refresh()

	def overlay(painter):
		if args.no_content:
			return
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		for (x, y, w, h), pane in zip(rects, panes):
			painter.save()
			face = QTransform(*pyrex.slabTransform(pane.style.slab, w, h).T.ravel()) * QTransform.fromTranslate(x, y)
			painter.setTransform(face)
			painter.drawImage(QRectF(0, 0, w, h), content, QRectF(x, y, w, h))
			painter.restore()
	view.setOverlay(overlay)

	image = view.grabImage(args.scale)
	image.save(args.out, 'PNG')
	print('wrote', args.out, image.width(), 'x', image.height(), '·', len(rects), 'slabs')
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
