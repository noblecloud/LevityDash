#!/usr/bin/env python
"""Dev-only: what each cloud quality preset, cost knob and feature switch costs on the wgpu engine, and what it does to the picture.

    VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/lvp_icd.json python src/LevityDash/devtools/sky_quality_bench.py JOBS_DIR OUT_DIR \
        [--suite presets,parts,knobs] [--jobs cumulus-off,storm-off,cumulus-cache] [--frames 4] [--bin tools/skyrender/target/release/skyjob]
    ... [--config NAME='--define Q_MARCH_MAX=200'] [--readme]

JOBS_DIR holds the Qt host's jobs (`sky_job_dump.py`); each suite entry is one `skyjob` run per job with the entry's arguments, the frame
pass is timed (median of the frames after the first, the sky time held still with `--step 0`) and the picture is compared with the
baseline entry (`high`, no switch off): mean absolute difference per 255. Presets also get a side by side still per job (OUT/<job>-presets.png:
one column per preset, a x4 difference strip under each). `--readme` prints the tables as Markdown (the quality README).

The bits of `--disable` are the shader's `DIS_` bits (clouds.frag header), the same ones `skydraw.PARTS` names on the Python side.
No GPU is needed: on Linux llvmpipe (`VK_ICD_FILENAMES` above) draws it, slowly; keep the jobs at 640 x 400.
"""
import argparse
import json
import re
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]

PRESETS = {name: ['--quality', name] for name in ('low', 'medium', 'high', 'ultra')}
#: the realism parts and the other switches: DIS_ bit values of clouds.frag
PARTS = {'silver': 1, 'orders': 2, 'neighbour': 4, 'sky-occlusion': 8, 'bounce': 16, 'relief': 32, 'self-shadow': 64, 'grain': 128, 'halo': 256}
SUITES = {
	'presets': PRESETS,
	'parts': {f'no {name}': ['--disable', str(bit)] for name, bit in PARTS.items()},
	'features': {
		'no contrail strokes': ['--no-contrails'],
		'wisps off': ['--wisp', '0'],
		'grain off': ['--disable', '128'],
		'halo off': ['--disable', '256'],
		'realism parts: none': ['--disable', '63'],
		'realism parts: none + no self-shadow': ['--disable', '127'],
	},
	'knobs': {
		'march cap 200': ['--define', 'Q_MARCH_MAX=200'],
		'steps 0.75x': ['--define', 'Q_STEPS_MID=36', '--define', 'Q_STEPS_LOW=48', '--define', 'Q_STEPS_LOW_FLAT=30'],
		'steps 1.5x': ['--define', 'Q_STEPS_MID=72', '--define', 'Q_STEPS_LOW=96', '--define', 'Q_STEPS_LOW_FLAT=60', '--define', 'Q_MARCH_MAX=480'],
		'dt max 0.25': ['--define', 'Q_DT_MAX=0.25'],
		'shadow steps 3': ['--define', 'Q_SHADOW_STEPS=3'],
		'cheap far 0.5': ['--define', 'Q_CHEAP_FAR=0.5'],
		'fbm cap 4': ['--define', 'Q_FBM_MAX=4', '--define', 'Q_BILLOW_MAX=4'],
		'cumulus octaves 2': ['--define', 'Q_CU_OCT=2'],
		'no fine cumulus lumps': ['--define', 'Q_CU_FINE=0'],
		'no erosion': ['--define', 'Q_ERODE=0'],
		'texture octaves 2': ['--define', 'Q_TEX_OCT=2'],
		'coarse stride 4': ['--define', 'Q_COARSE=4.0'],
	},
}


def run(binary: Path, job: Path, args: list[str], out: Path, frames: int) -> tuple[float, dict]:
	"""One skyjob run; (median frame-pass ms of frames 1.., the stage ms of the last frame)."""
	command = [str(binary), str(job), '--out', str(out), '--frames', str(frames), '--step', '0', *args]
	text = subprocess.run(command, capture_output=True, text=True, check=True).stderr
	frameMs = []
	stages = {}
	for line in text.splitlines():
		match = re.search(r'frame (\d+): (.*?) readback', line)
		if not match or int(match.group(1)) == 0:
			continue
		stages = {name: float(ms) for name, ms in re.findall(r'(\w+) (\d+(?:\.\d+)?) \(gpu', match.group(2))}
		frameMs.append(stages.get('contrails' if 'contrails' in job.name else 'frame', 0.0))
	return (statistics.median(frameMs) if frameMs else 0.0), stages


def diff(a: Path, b: Path) -> float:
	from PIL import Image
	import numpy as np
	x, y = (np.asarray(Image.open(p).convert('RGB')).astype(int) for p in (a, b))
	return float(abs(x - y).mean())


def sheet(columns: dict[str, Path], base: Path, target: Path) -> None:
	"""One picture, a column per entry (its name above, the x4 difference to `base` below)."""
	from PIL import Image, ImageDraw
	import numpy as np
	images = {name: Image.open(path).convert('RGB') for name, path in columns.items()}
	w, h = next(iter(images.values())).size
	out = Image.new('RGB', (w * len(images), h * 2 + 16), (20, 20, 20))
	reference = np.asarray(Image.open(base).convert('RGB')).astype(int)
	draw = ImageDraw.Draw(out)
	for i, (name, image) in enumerate(images.items()):
		out.paste(image, (i * w, 16))
		strip = np.clip(abs(np.asarray(image).astype(int) - reference) * 4, 0, 255).astype('uint8')
		out.paste(Image.fromarray(strip), (i * w, h + 16))
		draw.text((i * w + 4, 2), name, fill=(255, 255, 255))
	out.save(target)


def main() -> int:
	parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument('jobs', type=Path)
	parser.add_argument('out', type=Path)
	parser.add_argument('--suite', default='presets,parts,knobs')
	parser.add_argument('--only', default='cumulus-off,storm-off,cumulus-cache')
	parser.add_argument('--frames', type=int, default=4)
	parser.add_argument('--bin', type=Path, default=REPO / 'tools' / 'skyrender' / 'target' / 'release' / 'skyjob')
	parser.add_argument('--config', action='append', default=[], help="an extra entry, NAME='skyjob args'")
	parser.add_argument('--readme', action='store_true', help='print the tables as Markdown')
	args = parser.parse_args()
	args.out.mkdir(parents=True, exist_ok=True)
	names = [n for n in args.only.split(',') if n]
	suites = {s: SUITES[s] for s in args.suite.split(',') if s}
	if args.config:
		suites['custom'] = {c.split('=', 1)[0]: c.split('=', 1)[1].split() for c in args.config}
	results: dict = {}
	with tempfile.TemporaryDirectory() as tmp:
		tmp = Path(tmp)
		baseline = {}
		for name in names:
			job = args.jobs / f'{name}.json'
			baseline[name] = tmp / f'{name}-base.png'
			ms, stages = run(args.bin, job, [], baseline[name], args.frames)
			results[('baseline', name)] = (ms, 0.0, stages)
		for suite, entries in suites.items():
			for label, extra in entries.items():
				for name in names:
					png = tmp / f'{suite}-{label}-{name}.png'.replace(' ', '_')
					ms, stages = run(args.bin, args.jobs / f'{name}.json', extra, png, args.frames)
					results[(suite, label, name)] = (ms, diff(png, baseline[name]), stages)
					if suite == 'presets':
						target = args.out / f'{name}-{label}.png'
						target.write_bytes(png.read_bytes())
					print(f'{suite:8} {label:26} {name:14} {ms:7.0f} ms  diff {results[(suite, label, name)][1]:.3f}', flush=True)
		for name in names:
			if 'presets' in suites:
				sheet({label: args.out / f'{name}-{label}.png' for label in PRESETS}, args.out / f'{name}-high.png', args.out / f'{name}-presets.png')
	json.dump({'|'.join(k): v[:2] for k, v in results.items()}, open(args.out / 'bench.json', 'w'), indent=1)
	if args.readme:
		for suite, entries in suites.items():
			print(f'\n### {suite}\n')
			print('| setting | ' + ' | '.join(f'{n} ms | {n} diff' for n in names) + ' |')
			print('|---|' + '---:|---:|' * len(names))
			for label in entries:
				cells = []
				for name in names:
					ms, d, _ = results[(suite, label, name)]
					base = results[('baseline', name)][0]
					cells.append(f'{ms:.0f} ({ms / base * 100:.0f}%) | {d:.2f}')
				print(f'| {label} | ' + ' | '.join(cells) + ' |')
	return 0


if __name__ == '__main__':
	sys.exit(main())
