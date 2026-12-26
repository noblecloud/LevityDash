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
	rects = TOP_SLABS + sorted(rects)

	light = meta['light']
	lean = light['lean']
	n = math.hypot(*lean) or 1.0
	toward = (-lean[0] / n, -lean[1] / n)         # screen direction toward the light, y down
	tint = tuple(light['tint'])
	spec = {'style': 'frost', 'etched': {}, 'slab': {}, 'color': '#%02x%02x%02x' % tuple(round(255 * c) for c in tint),
	        'tint': '#dfe8f5', 'tint-amount': args.tint_amount, 'light': toward}
	if args.haze is not None:
		spec['etched'] = {'haze': args.haze}
	glass = pyrex.decode(spec)

	view = pyrex.GlassView(ground, interactive=False, use_gpu=False)
	view.resize(W, H)
	cx, cy = W / 2, H / 2
	slabs = pyrex.slabWall(rects, replace(glass.slab, tilt=tuple(args.tilt), **({'distance': args.distance} if args.distance else {})), about=(cx, cy))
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
