#!/usr/bin/env python
"""Dev-only: render the pin map (`docs/design-references/maps/map-pins.levity`) as a still and a short clip on made-up data.

    poetry run python src/LevityDash/devtools/map_pins_clip.py OUT_DIR [--seconds 60] [--fps 8] [--speed 20] [--size 1280x720]

The overlays run on a clock this script steps (`--speed` seconds of map time per second of clip), so a strike's whole
life, a ship's track and an old report's slow fade can be watched in a few seconds. Writes `still.png`, `frames/` and
`clip.mp4` when ffmpeg is there. Base map tiles are fetched from the network.
"""
import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _seed import seedEnvironment

seedEnvironment()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from LevityDash.devtools._boot import boot, pump, render_rect, shutdown

BOARD = Path(__file__).resolve().parents[3]/'docs'/'design-references'/'maps'/'map-pins.levity'


def main() -> int:
	parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument('out')
	parser.add_argument('--seconds', type=float, default=12.0, help='length of the clip')
	parser.add_argument('--fps', type=int, default=8)
	parser.add_argument('--speed', type=float, default=25.0, help='seconds of map time per second of clip')
	parser.add_argument('--size', default='1280x720')
	parser.add_argument('--board', default=str(BOARD))
	parser.add_argument('--scenario', default='hot-clear-day', help='read by _seed before the import; a throwaway config either way')
	parser.add_argument('--seed', help='unused: the render uses the seed of --scenario')
	args = parser.parse_args()
	out = Path(args.out)
	frames = out/'frames'
	shutil.rmtree(frames, ignore_errors=True)
	frames.mkdir(parents=True, exist_ok=True)
	width, height = (int(v) for v in args.size.lower().split('x'))
	app, dashboard = boot(levity=args.board, size=(width, height), settle=6.0, plugins=False)
	try:
		from LevityDash.devtools._boot import named_items
		item = named_items(dashboard.scene)['map']
		part = item._overlayPart
		# let the tiles arrive, then take the clock over: the story begins now and runs `--speed` times faster
		pump(app, 6.0)
		start = time.time()
		clock = [start]
		part.clock = lambda: clock[0]
		for layer in part.layers:   # the stories were told in real time while the tiles loaded: start them over at our clock
			layer.points.clear()
			layer.tracks.clear()
		part.setLayers(part.layers)
		count = int(args.seconds*args.fps)
		scene = dashboard.scene
		for i in range(count + 1):
			clock[0] = start + i*args.speed/args.fps
			part.tick()
			pump(app, 0.05)
			render_rect(scene, scene.sceneRect(), str(frames/f'f{i:04d}.png'), scale=1.0)
			if i == count*2//3:
				render_rect(scene, scene.sceneRect(), str(out/'still.png'), scale=2.0)
		print(f'{count + 1} frames in {frames}')
		if shutil.which('ffmpeg'):
			subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-framerate', str(args.fps), '-i', str(frames/'f%04d.png'),
				'-pix_fmt', 'yuv420p', '-crf', '20', str(out/'clip.mp4')], check=False)
		return 0
	finally:
		shutdown(dashboard)


if __name__ == '__main__':
	raise SystemExit(main())
