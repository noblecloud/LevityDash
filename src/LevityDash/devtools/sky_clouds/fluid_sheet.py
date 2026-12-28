#!/usr/bin/env python3
"""Before/after sheets for `[Sky] cloud-fluid` through the wgpu engine (`tools/skyrender` built with `cargo build --release --bin skyjob`).

    python fluid_sheet.py OUT_DIR [--lite 1] [--only cumulus,storm] [--levels 0,0.5,1] [--size 864x540]

Writes `<scene>_<level>.png` for every scene and level (strength 0 is the old picture byte for byte) and `sheet-<scene>.png`, a row of them.
Needs PIL for the sheets only. The side view's defines (Q_HEAP and the rest) go to skyjob with --define.
"""
import argparse
import json
import math
import os
import subprocess
import sys
from pathlib import Path

#: (low, mid, high cover, storm), the packed types (low + 4 mid + 8 high) and the sun elevation in rad, per scene.
SCENES = {
	'cumulus': ((0.33, 0.2, 0.2, 0.0), 0, 1.047),
	'stratocumulus': ((0.6621051959878331, 0.35481338923357547, 0.35481338923357547, 0.0), 1, 1.0471975511965976),  # the approved side-cumulus.json frame
	'broken': ((0.5, 0.30, 0.2, 0.0), 0, 0.8),
	'cirrus': ((0.12, 0.0, 0.85, 0.0), 0, 0.9),
	'storm': ((0.9, 0.3, 0.3, 0.8), 3, 0.7),
}
ROOT = Path(__file__).resolve().parents[4]


def job(name, scene, level, w, h, light=False):
	cover, types, sun = SCENES[scene]
	view = 70050.0 + (100000.0 if light else 0.0)
	speed = 0.6666666666666666
	data = [float(w), float(h), 1.3, view, 0.0, sun, -6.283185307179586, speed + 4.0 * round(level * 10), *cover, float(types), 0.096, 0.0576, 1234.5]
	return {'name': name, 'pixels': [w, h], 'data': data, 'light': light, 'flip': False, 'contrails': []}


def main(argv=None):
	p = argparse.ArgumentParser()
	p.add_argument('out')
	p.add_argument('--lite', type=int, default=1)
	p.add_argument('--only', default='')
	p.add_argument('--levels', default='0,0.5,1')
	p.add_argument('--size', default='864x540')
	p.add_argument('--light', action='store_true', help='the job carries the light picture (the Qt host does): the tile rides in its top rows')
	p.add_argument('--define', default='', help='more Q_NAME=value defines, comma separated')
	p.add_argument('--bin', default=str(ROOT / 'tools/skyrender/target/release/skyjob'))
	a = p.parse_args(argv)
	out = Path(a.out)
	out.mkdir(parents=True, exist_ok=True)
	w, h = (int(v) for v in a.size.split('x'))
	levels = [float(v) for v in a.levels.split(',')]
	env = dict(os.environ)
	env.setdefault('VK_ICD_FILENAMES', '/usr/share/vulkan/icd.d/lvp_icd.json')
	defines = ['--define', f'Q_HEAP=1,Q_HEAP_SMOOTH=0.5,Q_HEAP_LITE={a.lite},Q_HEAP_EDGE=1' + (',' + a.define if a.define else '')]  # (skyjob does not read LEVITY_SKYRENDER_DEFINES, skyserve does)
	names = [n for n in SCENES if not a.only or n in a.only.split(',')]
	for scene in names:
		files = []
		for level in levels:
			name = f'{scene}_{level:g}'
			jp = out / f'{name}.json'
			jp.write_text(json.dumps(job(name, scene, level, w, h, a.light)))
			png = out / f'{name}.png'
			subprocess.run([a.bin, str(jp), '--out', str(png)] + defines, env=env, check=True, capture_output=True)
			jp.unlink()
			files.append(png)
		try:
			from PIL import Image
		except ImportError:
			continue
		ims = [Image.open(f).convert('RGB') for f in files]
		sheet = Image.new('RGB', (w * len(ims), h))
		for i, im in enumerate(ims):
			sheet.paste(im, (i * w, 0))
		sheet.save(out / f'sheet-{scene}.png')
		print(scene, 'done')
	return 0


if __name__ == '__main__':
	sys.exit(main())
