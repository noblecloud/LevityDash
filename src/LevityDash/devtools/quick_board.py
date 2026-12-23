"""Dev: the whole board in one Qt Quick window (canvas/quickboard.py), against the QPainter board.

Boots a dashboard with a fixture scenario (like render_dashboard.py, but with a real window), swaps the window for the Quick
host, lets it settle, saves what the Quick window shows and, with --compare, the QPainter render of the same scene beside a
difference image. Under xvfb (llvmpipe) it proves the picture; the numbers that matter come from a GPU (lev).

  xvfb-run -a python src/LevityDash/devtools/quick_board.py OUT_DIR --levity X.levity --seed src/LevityDash/devtools/design-seed --scenario hot-clear-day [--compare] [--seconds 5]
"""
import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _seed import seedEnvironment

seedEnvironment()
os.environ.setdefault('QSG_RHI_BACKEND', 'opengl')
os.environ['LEVITY_GLASS_QUICK'] = '0'

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
_ARGV, sys.argv = sys.argv[1:], sys.argv[:1]


def main() -> int:
	p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	p.add_argument('out')
	p.add_argument('--levity')
	p.add_argument('--seed')
	p.add_argument('--scenario')
	p.add_argument('--size', default='1440x900')
	p.add_argument('--seconds', type=float, default=4.0)
	p.add_argument('--compare', action='store_true')
	args = p.parse_args(_ARGV)

	from LevityDash.devtools._boot import boot, pump, render_image, shutdown
	w, h = (int(v) for v in args.size.lower().split('x'))
	app, dashboard = boot(seed=args.seed, levity=args.levity, size=(w, h), windowed=True, settle=4.0)
	window = app.main_window
	from LevityDash.lib.ui.frontends.PySide.canvas import quickboard
	out = Path(args.out)
	out.mkdir(parents=True, exist_ok=True)
	scene = window.view.scene()
	if args.compare:
		image = render_image(scene, scene.sceneRect())
		image.save(str(out / 'qpainter.png'))
	board = quickboard.QuickBoard(window, window.view)
	window.quickGlass = board
	board.bind()
	pump(app, args.seconds)
	shot = board.quick.grabWindow()
	shot.save(str(out / 'quick.png'))
	print('quick window', shot.width(), 'x', shot.height(), 'tiles', len(board._tiles), 'faces', len(board._faces), 'cards', len(board.cardRows.rows))
	shutdown(dashboard)
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
