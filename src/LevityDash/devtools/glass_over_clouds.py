#!/usr/bin/env python
"""Dev-only: a dashboard in a real window with the cloud sky under it, grabbed from the screen.

    LEVITY_CLOUDS=1 QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1800x1100x24" python glass_over_clouds.py OUT.png --levity glass.levity --scenario hot-clear-day

`render_dashboard.py` renders the scene only, which has no clouds; the glass cards refract the layer under the view,
so this shows the real window.
"""
import argparse
import os
import sys
from pathlib import Path

os.environ.setdefault('LEVITY_CLOUDS', '1')
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _seed import seedEnvironment

seedEnvironment()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from LevityDash.devtools._boot import boot, pump, shutdown


def main() -> int:
	p = argparse.ArgumentParser()
	p.add_argument('out')
	p.add_argument('--levity')
	p.add_argument('--scenario')
	p.add_argument('--seed')
	p.add_argument('--size', default='1680x1000')
	p.add_argument('--wait', type=float, default=12.0)
	p.add_argument('--snap', help='also save the sky snapshot frost glass refracts (no items in it)')
	args = p.parse_args()
	w, _, h = args.size.partition('x')
	app, dashboard = boot(seed=args.seed, levity=args.levity, size=(int(w), int(h)), settle=4.0, windowed=True)
	try:
		window = app.main_window
		window.resize(int(w), int(h))
		window.show()
		window.move(0, 0)
		window.resize(int(w), int(h))
		pump(app, args.wait)
		from PySide6.QtCore import QTimer
		layer = getattr(dashboard.scene, 'skyLayer', None)
		print('sky layer', layer, 'frames', getattr(layer, 'frameId', None), 'glass cards', len(dashboard.scene.glassBorders), [(round(c[1]), round(c[0]), c[6].haze, c[6].depth) for c in layer._glassCards()] if layer is not None and hasattr(layer, '_glassCards') else None)
		from PySide6.QtWidgets import QWidget
		kinds = sorted({type(c).__name__ for c in window.findChildren(QWidget)} & {'CloudSkyLayer', 'CanvasSceneLayer', 'QCanvasPainterWidget', 'QRhiWidget'})
		print('GPU widgets in the window tree:', kinds or 'none')
		pump(app, 1.0)
		if args.snap and layer is not None:
			snap = layer.snapshot(int(w), int(h))
			print('snapshot', snap and (snap.width(), snap.height()))
			if snap is not None:
				snap.save(args.snap)
		canvasLayer = getattr(window, 'canvasLayer', None)
		if canvasLayer is not None:
			# Under Xvfb the screen can keep showing the frame from before the last card face arrived until the layer is
			# asked for one more (a framebuffer grab shows it right at once): ask, so the grab is of the settled frame.
			canvasLayer.update()
			pump(app, 1.0)
		image = app.primaryScreen().grabWindow(0)
		image.save(args.out)
		print('saved', args.out, image.width(), image.height())
		return 0
	finally:
		shutdown(dashboard)


if __name__ == '__main__':
	raise SystemExit(main())
