#!/usr/bin/env python
"""Render every picture the docs use.

    poetry run python docs/_scripts/make_pictures.py              # all
    poetry run python docs/_scripts/make_pictures.py --only themes first-step-3
    poetry run python docs/_scripts/make_pictures.py --list

Each entry in `PICTURES` is one WebP under `docs/_images/`. A `Shot` is one dashboard rendered with
`devtools/render_dashboard.py` in a subprocess; a `Tiles` is several shots put side by side, each with a
label under it. Data is the Fixture scenario at a frozen time, in America/New_York, so two runs agree.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QImage, QPainter

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / 'docs'
IMAGES = DOCS / '_images'
RENDER = ROOT / 'src' / 'LevityDash' / 'devtools' / 'render_dashboard.py'
SEED = ROOT / 'src' / 'LevityDash' / 'devtools' / 'design-seed'
FONT = ROOT / 'src' / 'LevityDash' / 'resources' / 'fonts' / 'Nunito' / 'Nunito-Bold.ttf'

NOON = '2026-12-22T13:00:00'
SUNSET = '2026-12-22T16:28:00'
NIGHT = '2026-12-23T22:30:00'
RAIN = '2026-12-24T13:00:00'
SNOW = '2026-12-25T20:00:00'
COLD = '2026-12-29T07:00:00'

QUALITY = 92


@dataclass
class Shot:
	levity: str                     # relative to docs/
	size: str = '1600x900'
	time: str = NOON
	theme: str | None = None
	scenario: str = 'live-week'
	width: int | None = None        # width of the saved picture; default is the render's
	edits: tuple = ()               # (old, new) text changes made to a copy of the file before the render
	settle: int | None = None       # seconds to let the board finish drawing before the picture
	sky: bool = False               # draw the cloud sky too (needs the sky engine and a display, see `skySeed`)


@dataclass
class Tiles:
	tiles: list                     # (label, Shot)
	columns: int = 3
	width: int = 1600
	background: str = '#05070d'
	text: str = '#f4f7fd'
	labelHeight: int = 56
	gap: int = 16


def feature(name: str, **kwargs) -> Shot:
	return Shot(f'examples/features/{name}.levity', **kwargs)


PICTURES: dict[str, Shot | Tiles] = {}

# the tutorial
for n, time in ((1, NOON), (2, NOON), (3, NOON), (4, SUNSET), (5, SUNSET)):
	PICTURES[f'docs/first-step-{n}'] = Shot(f'examples/first/step-{n}.levity', time=time)

# feature pages
THEMES = ('default', 'dusk', 'paper', 'neon', 'neon-day', 'mono', 'ember', 'eink', 'contrast')
PICTURES.update({
	'docs/themes': Tiles([(name, feature('theme-board', size='640x360', theme=name)) for name in THEMES], columns=3),
	'docs/bar': feature('bars', time=NIGHT),
	'docs/table': feature('table', size='1600x760'),
	'docs/switch': Tiles(
		[
			('dry: the last child, no when:', feature('switch', size='560x440', time=NOON)),
			('when: it rains', feature('switch', size='560x440', time='2026-12-24T02:00:00')),
			('when: it is under 36°F', feature('switch', size='560x440', time=COLD)),
		], columns=3, labelHeight=64,
	),
	'docs/band': feature('band', size='1600x620'),
	'docs/split': feature('split'),
	'docs/presets': feature('presets', size='1800x1080', width=1600),
	'docs/layout': feature('bento', time=RAIN),
	'docs/expressions': feature('expressions'),
	'docs/bindings': feature('bindings', size='1600x560'),
	'docs/variables': Tiles(
		[
			("highlight: '#14d8f0'", feature('variables-cyan', size='800x600')),
			("highlight: '#ffb224'", feature('variables-amber', size='800x600')),
		], columns=2,
	),
	'docs/size-groups': Tiles(
		[
			('without a size group', feature('size-groups-before', size='1600x420')),
			('matchingGroup: global.value', feature('size-groups-after', size='1600x420')),
		], columns=1,
	),
	'docs/graph-styles': feature('graph-styles', time=RAIN),
	'docs/gauges': feature('gauges', size='1600x620'),
	'docs/polar': feature('polar', size='1600x680', time=SUNSET),
	'docs/clock': feature('clocks', size='1600x720'),
})

# larger boards for the gallery: the text looks need sensors, the showcase boards run on made-up data
for name, time in (('greenhouse', NIGHT), ('neon-night', NIGHT)):
	PICTURES[f'examples/{name}'] = Shot(f'design-references/dashboards/{name}.levity', size='2880x1800', time=time, width=2000)
# The home board: the dashboard LevityDash is developed on, straight from the design seed. In a headless render its moon
# comes out larger than in a window and touches the am/pm, so the pictures draw it a little smaller.
HOME = '../src/LevityDash/devtools/design-seed/saves/dashboards/default.levity'
# 24-hour time, no am/pm, and a bare sky (its colour, sun, moon and stars; no clouds or contrails). A placeholder
# until a time lapse of the finished live board replaces it.
AM_PM = """            - format: '%p'
              font: Allo Variable
              font-axes: {wght: 700, ROND: 100}
              tracking: 0.03
              corner: 0.05
              color: '#fbf7ec'
              change-animation: none
              text-effect: {style: cloud}
              alignment: BottomLeft
              filters: [Lower]
              format-hint: pm
              size: 42%
              align-to: {to: time, y: baseline}
"""
HOME_EDITS = (
	(AM_PM, ''),
	("'%-I:%M'", "'%H:%M'"), ("format-hint: ['0:00', '10:00']", "format-hint: ['00:00']"),
	("spacingIntervals: '6, 12'}", "spacingIntervals: '6, 12', format: '%H:00'}"),
)
for label, time in (('noon', NOON), ('sunset', SUNSET), ('night', NIGHT), ('rain', RAIN)):
	PICTURES[f'examples/home-{label}'] = Shot(HOME, size='2880x1800', time=time, width=2000, edits=HOME_EDITS, settle=20)
# pictures that exist already (path relative to docs/), only made smaller
COPIES = {f'examples/showcase-{name}': f'design-references/showcase/{name}.png' for name in ('grid', 'grow', 'rack', 'tide')}


# boards that change with the weather get one picture per moment
MOMENTS = {
	'rain-or-shine': {
		'sun': '2026-12-22T14:00:00', 'rain': '2026-12-24T06:30:00', 'wind': '2026-12-23T15:00:00', 'snow': SNOW,
	},
	'hallway': {'rain': NIGHT, 'sun': NOON, 'snow': '2026-12-25T14:00:00'},
}


def examplePictures() -> dict:
	"""Entries for docs/examples/*.levity, read from the render line in each file's header."""
	import re

	found = {}
	for path in sorted((DOCS / 'examples').glob('*.levity')):
		header = []
		for line in path.read_text(encoding='utf-8').splitlines():
			if not line.startswith('#'):
				break
			header.append(line.lstrip('# '))
		text = ' '.join(header)

		def value(flag: str, default: str) -> str:
			match = re.search(rf'--{flag}[ =]+([^\s`]+)', text)
			return match.group(1).rstrip('.,') if match else default

		size = value('size', '1920x1200')
		w, h = (int(n) for n in size.split('x'))
		if max(w, h) < 2500:  # draw at twice the size, so the saved picture is sharp
			size = f'{w * 2}x{h * 2}'
		shot = Shot(
			f'examples/{path.name}', size=size, time=value('freeze-time', NOON),
			scenario=value('scenario', 'live-week'), width=1080 if h > w else 2000,
		)
		if path.stem in MOMENTS:
			for label, time in MOMENTS[path.stem].items():
				found[f'examples/{path.stem}-{label}'] = replace(shot, time=time)
		else:
			found[f'examples/{path.stem}'] = shot
	return found


# The live display's [Sky] settings, for the pictures that show its clouds. They need `tools/skyrender` built
# (`cargo build --release` there) and an X display: run this script under `xvfb-run` on a machine without one.
SKY = '''
[Sky]
clouds = true
cloud-gpu = true
cloud-gpu-delay = 0
sky-engine = "wgpu"
cloud-light-cache = true
cloud-side = true
cloud-side-quality = "light"
cloud-realism = 0.0
clouds-wisp = 2.0
clouds-scale = 0.3
clouds-span = 3
luminosity = 1.0
star-max-scale = 1
contrails = true
contrail-reach = 46
engine-chunks = 8
engine-yield-ratio = 1.0
gpu-glass = false
'''
SKY_BINARY = ROOT / 'tools' / 'skyrender' / 'target' / 'release' / 'skyserve'


def skySeed(folder: Path) -> Path:
	"""A copy of the design seed with `SKY` added to its config."""
	if not SKY_BINARY.exists():
		raise RuntimeError(f'build the sky engine first: cargo build --release in {SKY_BINARY.parents[2]}')
	seed = folder / 'sky-seed'
	if not seed.exists():
		shutil.copytree(SEED, seed)
		config = seed / 'config.toml'
		text = re.sub(r'(?ms)^\[Sky\]\n.*?(?=^\[|\Z)', '', config.read_text(encoding='utf-8'))
		config.write_text(text + SKY, encoding='utf-8')
	return seed


def render(shot: Shot, out: Path) -> None:
	levity = DOCS / shot.levity
	if shot.edits:
		text = levity.read_text(encoding='utf-8')
		for old, new in shot.edits:
			if old not in text:
				raise RuntimeError(f'{shot.levity} no longer says {old!r}')
			text = text.replace(old, new)
		levity = out.with_name(levity.name)
		levity.write_text(text, encoding='utf-8')
	seed = skySeed(out.parent) if shot.sky else SEED
	command = [
		sys.executable, str(RENDER), str(out), '--levity', str(levity), '--seed', str(seed),
		'--scenario', shot.scenario, '--size', shot.size, '--freeze-time', shot.time,
	]
	if shot.sky:
		command += ['--settle', '90']  # the sky's first frame compiles its shaders
	elif shot.settle:
		command += ['--settle', str(shot.settle)]
	if shot.theme:
		command += ['--theme', shot.theme]
	env = {**os.environ, 'TZ': 'America/New_York', 'QT_QPA_PLATFORM': 'offscreen'}
	# no network, so no live radar: two runs draw the same picture
	env.update({name: 'http://127.0.0.1:9' for name in ('HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy')})
	if shot.sky:
		env.update(
			QT_QPA_PLATFORM='xcb' if sys.platform.startswith('linux') else env.get('QT_QPA_PLATFORM', ''),
			LEVITY_SKY_ENGINE='wgpu', LEVITY_SKYRENDER_BIN=str(SKY_BINARY), LEVITY_SKY_SERVICE_DIR=str(out.parent / 'svc'),
			LEVITY_SKY_SERVICE_IDLE='30',
		)
		if sys.platform == 'darwin':
			del env['QT_QPA_PLATFORM']
	env['PYTHONPATH'] = os.pathsep.join(filter(None, [str(ROOT / 'src'), env.get('PYTHONPATH')]))
	done = subprocess.run(command, env=env, capture_output=True, text=True, timeout=600 if shot.sky else 240)
	log = done.stdout + done.stderr
	# 'could not be dumped' only concerns saving (the milk-clock preset raises it), not the picture
	bad = [
		line for line in log.splitlines()
		if 'error tile' in line or 'toQGradient' in line or ('could not' in line.lower() and 'be dumped' not in line)
	]
	if done.returncode or bad or not out.exists():
		raise RuntimeError(f'render of {shot.levity} failed:\n' + '\n'.join(bad or log.splitlines()[-15:]))


def loadImage(shot: Shot, folder: Path) -> QImage:
	out = folder / 'shot.png'
	out.unlink(missing_ok=True)
	render(shot, out)
	image = QImage(str(out))
	if shot.width and shot.width != image.width():
		image = image.scaledToWidth(shot.width, Qt.TransformationMode.SmoothTransformation)
	return image


def tile(spec: Tiles, folder: Path) -> QImage:
	columns, gap = spec.columns, spec.gap
	cell = (spec.width - gap * (columns + 1)) // columns
	images = [
		(label, loadImage(shot, folder).scaledToWidth(cell, Qt.TransformationMode.SmoothTransformation))
		for label, shot in spec.tiles
	]
	tileHeight = max(image.height() for _, image in images) + spec.labelHeight
	rows = (len(images) + columns - 1) // columns
	canvas = QImage(spec.width, rows * (tileHeight + gap) + gap, QImage.Format.Format_RGB32)
	canvas.fill(QColor(spec.background))
	family = QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(str(FONT)))[0]
	font = QFont(family)
	font.setBold(True)
	font.setPixelSize(int(spec.labelHeight * 0.55))
	painter = QPainter(canvas)
	painter.setFont(font)
	painter.setPen(QColor(spec.text))
	for i, (label, image) in enumerate(images):
		x = gap + (i % columns) * (cell + gap)
		y = gap + (i // columns) * (tileHeight + gap)
		painter.drawImage(x, y, image)
		painter.drawText(QRect(x, y + image.height(), cell, spec.labelHeight), Qt.AlignmentFlag.AlignCenter, label)
	painter.end()
	return canvas


def main() -> int:
	pictures = {**PICTURES, **COPIES, **examplePictures()}
	parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument('--only', nargs='+', metavar='NAME', help='picture names, with or without the folder')
	parser.add_argument('--list', action='store_true', help='list the pictures and stop')
	args = parser.parse_args()
	names = list(pictures)
	if args.only:
		names = [n for n in pictures if n in args.only or n.split('/')[-1] in args.only]
		if missing := [n for n in args.only if not any(n in (p, p.split('/')[-1]) for p in pictures)]:
			parser.error(f'no picture named {", ".join(missing)}')
	if args.list:
		print('\n'.join(names))
		return 0

	app = QGuiApplication.instance() or QGuiApplication([])
	failed = []
	with tempfile.TemporaryDirectory(prefix='levity-pictures-') as temp:
		for name in names:
			spec = pictures[name]
			try:
				if isinstance(spec, str):
					image = QImage(str(DOCS / spec)).scaledToWidth(2000, Qt.TransformationMode.SmoothTransformation)
				else:
					image = tile(spec, Path(temp)) if isinstance(spec, Tiles) else loadImage(spec, Path(temp))
				out = IMAGES / f'{name}.webp'
				out.parent.mkdir(parents=True, exist_ok=True)
				if not image.save(str(out), 'WEBP', QUALITY):
					raise RuntimeError(f'Qt could not write {out}')
				print(f'{out.relative_to(ROOT)}  {image.width()}x{image.height()}  {out.stat().st_size // 1024} KB', flush=True)
			except Exception as e:
				failed.append(name)
				print(f'{name}: {e}', file=sys.stderr, flush=True)
	if failed:
		print('failed: ' + ', '.join(failed), file=sys.stderr)
	return 1 if failed else 0


if __name__ == '__main__':
	raise SystemExit(main())
