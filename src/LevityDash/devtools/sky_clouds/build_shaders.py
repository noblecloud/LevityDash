"""Build clouds.frag into clouds.frag.qsb (what qt_add_custom_brush_shaders does, without CMake).

Canvas Painter's build step replaces `QC_INCLUDE "customfrag.glsl"` with the declarations of the brush
interface, then runs qsb. PySide6 ships qsb but not that header, so pass its path (it is in the
qtcanvaspainter sources, tools/qcshadergen/shader_includes/customfrag.glsl, GPL-3.0 with the Qt exception).

	python build_shaders.py /path/to/shader_includes

writes `clouds.frag.qsb` and `clouds-tile.frag.qsb` (`-D NOISE_TILE`).
"""
import pathlib
import re
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).parent
#: Where the app loads the shader from (the cloud sky layer, `canvas/cloudsky.py`).
SHADERS = HERE.parents[1] / 'lib' / 'ui' / 'frontends' / 'PySide' / 'canvas' / 'shaders'


def build(includes: pathlib.Path, source: pathlib.Path = SHADERS / 'clouds.frag', define: str | None = None, name: str | None = None):
	text = source.read_text()
	text = re.sub(r'QC_INCLUDE\s+"([^"]+)"', lambda m: (includes / m.group(1)).read_text(), text)
	with tempfile.TemporaryDirectory() as tmp:
		expanded = pathlib.Path(tmp) / source.name
		expanded.write_text(text)
		out = source.with_name(name) if name else source.with_suffix(source.suffix + '.qsb')
		flags = ['-D', define] if define else []
		subprocess.run(['pyside6-qsb', '--glsl', '300es,150,130', '--hlsl', '50', '--msl', '12', *flags, '-o', str(out), str(expanded)], check=True)
	return out


if __name__ == '__main__':
	includes = pathlib.Path(sys.argv[1])
	print(build(includes))
	# The same source with the noise tile for value noise (`[Sky] cloud-noise-tile`), a longer compile that only those frames pay.
	print(build(includes, define='NOISE_TILE', name='clouds-tile.frag.qsb'))
