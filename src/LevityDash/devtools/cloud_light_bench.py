#!/usr/bin/env python
"""Dev-only: the cloud sky with and without the light cache (`[Sky] cloud-light-cache`) and realism (`cloud-realism`), side by side.

    python src/LevityDash/devtools/cloud_light_bench.py OUT_DIR [--size 640x400] [--frames 5] [--scenes cumulus,storm]
                                                       [--variants off,cache,real] [--sun 60] [--high 0.0]

For each scene and variant it renders `--frames` frames in the render thread (`canvas/skythread.py`, the engine the live display
uses, nothing of yours: every LevityDash directory is a temp folder), saves `OUT_DIR/<scene>-<variant>.png`, and prints the
median render milliseconds (the first frame of a cache variant also bakes: it is shown on its own) and the mean absolute colour
difference from the `off` picture. Variants: `off` (the march as it was), `cache` (light cache, no realism), `real` (cache + realism 0.6).
"""
import argparse
import os
import statistics
import sys
import time
from pathlib import Path

_ARGV, sys.argv = sys.argv[1:], sys.argv[:1]
os.environ['LEVITYDASH_CONFIG_DEBUG'] = '1'
os.environ.pop('LEVITYDASH_CONFIG_SEED', None)
os.environ.setdefault('LEVITY_LOG_PLAIN', '1')
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from LevityDash.lib.ui.frontends.PySide.canvas.skysource import SkySource  # noqa: E402
from LevityDash.lib.ui.frontends.PySide.canvas.skythread import SkyThread  # noqa: E402
from LevityDash.devtools.cloud_gpu_probe import groundImage  # noqa: E402
from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer  # noqa: E402

SCENES = {
	'clear': dict(low=0.0, mid=0.0, high=0.0, code=0, sun=40.0),
	'cumulus': dict(low=0.4, mid=0.1, high=0.1, code=2, sun=60.0),
	'cumulus-low-sun': dict(low=0.45, mid=0.0, high=0.0, code=2, sun=12.0),
	'broken': dict(low=0.7, mid=0.3, high=0.2, code=3, sun=35.0),
	'storm': dict(low=0.95, mid=0.9, high=0.8, code=95, sun=20.0),
}
VARIANTS = {'off': (False, 0.0), 'cache': (True, 0.0), 'real': (True, 0.6), 'air': (False, 0.0)}


def main():
	parser = argparse.ArgumentParser(description=__doc__.split('\n')[1])
	parser.add_argument('out')
	parser.add_argument('--size', default='640x400')
	parser.add_argument('--frames', type=int, default=5)
	parser.add_argument('--scenes', default='cumulus,cumulus-low-sun,broken,storm')
	parser.add_argument('--variants', default='off,cache,real')
	parser.add_argument('--sun', type=float, default=None, help='override the scene sun elevation')
	args = parser.parse_args(_ARGV)
	out = Path(args.out)
	out.mkdir(parents=True, exist_ok=True)
	w, h = (int(v) for v in args.size.lower().split('x'))
	app = QCoreApplication.instance()
	thread = SkyThread('rhi')
	ground = groundImage(w, h)
	source = SkySource(None)
	source.facing = 180.0
	source.sunAz = 180.0
	source.clock = 1234.5
	loop = QEventLoop()
	box = {}
	thread.started.connect(lambda info: (box.update(info=info), loop.quit()))
	thread.failed.connect(lambda reason: (box.update(error=reason), loop.quit()))
	thread.sky.connect(lambda image, timings: (box.update(image=image, timings=timings), loop.quit()))
	QTimer.singleShot(120000, loop.quit)
	thread.begin()
	loop.exec()
	if 'error' in box or 'info' not in box:
		print('engine failed:', box.get('error', 'timeout'))
		return 1
	print('engine:', box['info'].get('device'))
	base = {}
	for scene in args.scenes.split(','):
		for variant in args.variants.split(','):
			cache, realism = VARIANTS[variant]
			source.inputs.update(SCENES[scene])
			if args.sun is not None:
				source.inputs['sun'] = args.sun
			source.o['cloud-light-cache'] = cache
			source.o['cloud-realism'] = realism
			source.o['cloud-atmosphere'] = 1.0 if variant == 'air' else 0.0
			session = f'{scene}-{variant}'
			times, first = [], None
			for n in range(args.frames):
				box.clear()
				source.clock = 1234.5 + n * 0.01
				data = source._skyData(w, h, 2)
				thread.requestSky((w, h), data, ground, f'ground-{w}', 1.0, 0, session)
				QTimer.singleShot(120000, loop.quit)
				loop.exec()
				if 'image' not in box:
					print(f'{session}: no frame')
					return 1
				t = box['timings']
				if n == 0:
					first = t['render']
				else:
					times.append(t['render'])
			path = out / f'{session}.png'
			box['image'].save(str(path))
			import numpy as np
			arr = np.frombuffer(bytes(box['image'].constBits()), np.uint8).reshape(h, box['image'].bytesPerLine() // 4, 4)[:, :w, :3].astype(float)
			if variant == 'off':
				base[scene] = arr
			diff = float(np.abs(arr - base[scene]).mean()) if scene in base else float('nan')
			print(f'{scene:16s} {variant:6s} first {first:7.0f} ms  steady median {statistics.median(times) if times else 0:7.1f} ms  light-bake {box["timings"].get("light", 0):5.1f} ms  mean |diff| vs off {diff:5.2f}/255', flush=True)
	thread.stop()
	return 0


if __name__ == '__main__':
	status = main()
	sys.stdout.flush()
	os._exit(status or 0)
