"""Builds the snow playground: one web page with sliders for everything Precipitation.qml can do, to find a look by hand.

  python src/LevityDash/devtools/make_snow_playground.py snow-playground.html

The page runs the board's own shaders (glass_quick/shaders/precip.frag, flakes.vert, flakes.frag, turned into WebGL 2 by pyside6-qsb), its
own wind (glass_quick/fall.js) and its own flakes (precip_atlas.png), so what it shows is what the board draws. Build it again after
changing any of them. The page itself is glass_quick/snow_playground.html.
"""
from __future__ import annotations

import base64
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent / 'glass_quick'


def webgl(source: Path) -> str:
	"""The shader as GLSL ES 3.00."""
	with tempfile.TemporaryDirectory() as folder:
		pack, text = Path(folder) / 'pack.qsb', Path(folder) / 'shader.txt'
		subprocess.run(['pyside6-qsb', '--glsl', '300 es', '-o', str(pack), str(source)], check=True)
		subprocess.run(['pyside6-qsb', '-x', 'glsl,300 es', '-o', str(text), str(pack)], check=True, stdout=subprocess.DEVNULL)
		return text.read_text()


def build(out: Path) -> None:
	page = (HERE / 'snow_playground.html').read_text(encoding='utf-8')
	shaders = {name.replace('.', '_'): webgl(HERE / 'shaders' / name) for name in ('precip.frag', 'flakes.vert', 'flakes.frag')}
	parts = {
		'/*SHADERS*/': 'const SHADERS = ' + json.dumps(shaders, indent='\t').replace('</', '<\\/'),
		'/*FALL*/': (HERE / 'fall.js').read_text(encoding='utf-8').replace('.pragma library\n', ''),
		'/*ATLAS*/': 'const ATLAS = "data:image/png;base64,' + base64.b64encode((HERE / 'precip_atlas.png').read_bytes()).decode() + '"',
	}
	for mark, text in parts.items():
		if page.count(mark) != 1:
			raise SystemExit(f'snow_playground.html must have {mark} once')
		page = page.replace(mark, text)
	out.write_text(page, encoding='utf-8')
	print(out, out.stat().st_size, 'bytes')


if __name__ == '__main__':
	build(Path(sys.argv[1] if len(sys.argv) > 1 else 'snow-playground.html'))
