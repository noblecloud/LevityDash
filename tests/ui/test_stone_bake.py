"""Stone pictures and the shared ice code: baked tiles, per-number pictures, drift."""
import hashlib
import re
import sys

import numpy as np
import pytest

from LevityDash.lib.ui.frontends.PySide import thermalgpu

QL = thermalgpu.LAVA_QUICK
if str(QL) not in sys.path:
	sys.path.append(str(QL))


@pytest.fixture(scope='module')
def app(dashboard):
	return dashboard.app


def image_array(picture):
	picture = picture.convertToFormat(picture.Format.Format_RGB888) if hasattr(picture, 'convertToFormat') else picture.convertToFormat(picture.Format.Format_RGB888)
	return np.frombuffer(picture.constBits(), np.uint8).reshape(picture.height(), picture.bytesPerLine())[:, :picture.width() * 3].reshape(picture.height(), picture.width(), 3).copy()


def digest(picture) -> str:
	a = image_array(picture)
	return hashlib.sha1(a.tobytes()).hexdigest()


def test_tiles_are_opaque_seamless_and_sized(app):
	import bake
	from PySide6.QtGui import QImage
	stone, beads = bake.stone(), bake.beads()
	for picture, name in ((stone, 'stone'), (beads, 'beads')):
		assert picture.width() == 528 and picture.height() == 528, name
		assert picture.format() == QImage.Format.Format_RGB888, name
		assert not picture.hasAlphaChannel()
	# periodic: the 8 px border repeats the opposite edge
	a = image_array(stone)
	assert np.abs(a[:8].astype(int) - a[512:520].astype(int)).max() <= 1
	b = image_array(beads)
	assert np.abs(b[:8].astype(int) - b[512:520].astype(int)).max() <= 1
	# the flecks are sparse
	assert ((image_array(stone)[..., 1] > 200).mean()) < 0.03
	# beads have three sizes and the height is a hemisphere
	assert image_array(beads)[..., 0].max() >= 250
	assert digest(bake.stone()) == digest(stone) and digest(bake.beads()) == digest(beads)


def test_pictures_are_deterministic_and_keep_shape_and_light(app):
	import bake
	from bake import _up, bake as bake_one, outline, swell
	from freeze import chip
	import zlib
	times = {}
	first = bake.stonepictures('62°', 20.0, times=times, axes=None)
	second = bake.stonepictures('62°', 20.0, axes=None)
	assert set(first) == {'shape', 'light', 'stoneseams', 'iceshape', 'icelight', 'veins', 'lens', 'breaks'}
	for name in first:
		assert digest(first[name]) == digest(second[name]), name
		assert not first[name].hasAlphaChannel(), name
	# stoneseams does not change shape.png / light.png: the same field and bake without seams gives the same bytes
	seed = zlib.crc32('62°'.encode())
	field, _ = outline('62°', False, None, bake.FONT, 1.0)
	field, _ = chip(field, 0.6, seed, 0.4)
	shape, light, _ = bake_one('62°', {}, False, field)
	assert digest(shape) == digest(first['shape'])
	assert digest(light) == digest(first['light'])
	# ice pictures are the ice look's own, byte for byte
	from freeze import freeze, weather
	args, _ = weather(20.0)
	ice = freeze('62°', None, bake.FONT, **args)
	assert digest(ice['shape']) == digest(first['iceshape'])
	assert digest(ice['veins']) == digest(first['veins'])


def test_stoneseams_encodes_seams_reach_and_thickness(app):
	import bake
	pics = bake.stonepictures('62°', 20.0)
	seams = image_array(pics['stoneseams'])
	h, w, _ = seams.shape
	upper, lower = seams[:h // 2], seams[h // 2:]
	r = upper[..., 0].astype(float) / 255
	g = upper[..., 1].astype(float) / 255
	shape_inside = image_array(pics['shape'])[:, :, 1] < 127
	iy = (np.arange(upper.shape[0]) * shape_inside.shape[0] // upper.shape[0]).clip(0, shape_inside.shape[0] - 1)
	ix = (np.arange(upper.shape[1]) * shape_inside.shape[1] // upper.shape[1]).clip(0, shape_inside.shape[1] - 1)
	inside = shape_inside[np.ix_(iy, ix)]
	# seam centre lines sit at 0.5 in R; the plates away from them are brighter
	assert ((r < 0.56).mean()) > 0.005
	assert np.abs(r[r < 0.53].mean() - 0.5) < 0.02
	assert r[inside].mean() > 0.45
	# seam width exists where the seams are
	assert (g[r < 0.55] > 0.01).mean() > 0.8
	# ice reach is small at the outline and larger in the middle
	reach = lower[..., 1].astype(float) / 255
	assert reach[inside].max() > 0.7 and reach[inside].min() < 0.05
	# thickness is the plate thickness from the crust idea (/0.06)
	thick = lower[..., 0].astype(float) / 255
	assert thick[inside].max() > 0.4 and thick[inside].min() < 0.05
	assert np.mean(lower[~inside][:, 1] < 5) > 0.8    # no ice reach outside the digit


def _functions(source: str) -> dict:
	"""Top-level GLSL function bodies by name."""
	found = {}
	for match in re.finditer(r'^(?:vec[234]|float|void|bool|int)\s+(\w+)\s*\([^)]*\)\s*\{', source, re.M):
		name, start = match.group(1), match.start()
		depth, i = 0, source.index('{', start)
		while True:
			if source[i] == '{':
				depth += 1
			elif source[i] == '}':
				depth -= 1
				if depth == 0:
					break
			i += 1
		found[name] = source[start:i + 1]
	return found


def test_the_ice_code_in_stone_has_not_drifted_from_ice_frag():
	ice_src = (QL / 'shaders' / 'ice.frag').read_text()
	stone_src = (QL / 'shaders' / 'stone.frag').read_text()
	ice = _functions(ice_src)
	stone = _functions(stone_src)
	# ice.frag reads the ground sampler directly; stone reads it through `beneath` so the embedded stone shows.
	normal = lambda text: re.sub(r'texture\(\s*ground\s*,\s*', 'beneath(', re.sub(r'\bfrostTile\b', 'rime', text)).replace('beneath( ', 'beneath(')
	shared = ['crystals', 'drawn', 'upper', 'lower', 'away', 'facing', 'body', 'looking', 'through', 'bent', 'lit', 'lantern', 'turning', 'hanging', 'drops']
	for name in shared:
		assert name in ice and name in stone, name
		assert normal(ice[name]) == normal(stone[name]), f'{name} differs between ice.frag and stone.frag'
	# and the copied main body
	body_ice = ice_src.split('void main() {', 1)[1].rsplit('}', 1)[0]
	body_stone = stone['iceMain'].split('{', 1)[1].rsplit('}', 1)[0]
	strip = lambda text: normal(text.replace('vec2 uv = qt_TexCoord0, at = uv * FIELD;', 'vec2 at = uv * FIELD;'))
	body_ice = strip(body_ice)
	body_stone = strip(body_stone)
	body_ice = re.sub(r'if \(cover <= 0\.0\) \{ fragColor = vec4\(wet > 0\.0 \? drops\(at, back\) : back, 1\.0\) \* qt_Opacity; return; \}', 'if (cover <= 0.0) return wet > 0.0 ? drops(at, back) : back;', body_ice)
	body_ice = body_ice.replace('fragColor = vec4(mix(back, ice, cover), 1.0) * qt_Opacity;', 'return mix(back, ice, cover);')
	compact = lambda text: re.sub(r'\s+', ' ', text).strip()
	assert compact(body_ice) == compact(body_stone)


def test_the_dry_rock_block_bakes_deterministically(app):
	import rock
	from bake import FIELD
	times = {}
	first = rock.rockpictures('62°', 16.67, times=times)
	second = rock.rockpictures('62°', 16.67)
	assert set(first) == {'rock', 'shape'}
	for name in first:
		assert digest(first[name]) == digest(second[name]), name
		assert not first[name].hasAlphaChannel(), name
		tall = 2 if name == 'rock' else 1
		assert first[name].width() == round(FIELD[0] * 400) and first[name].height() == round(FIELD[1] * 400) * tall, name
	assert times['carve'] > 0 and times['trace'] > 0 and times['pictures'] > 0
	a = image_array(first['rock']).astype(float) / 255
	h = a.shape[0] // 2
	upper, lower = a[:h], a[h:]
	cov = lower[..., 2]
	inside = cov > 0.9
	assert inside.sum() > 30000                       # the block covers a real glyph
	assert cov.min() < 0.05 and cov.max() > 0.98      # and fades to the background
	# normals lean upright and are not flat grey
	nx, ny = upper[..., 0] * 2 - 1, upper[..., 1] * 2 - 1
	assert np.abs(nx[inside]).mean() > 0.02 and np.abs(ny[inside]).mean() > 0.02
	# depth runs from the front face (1) back into the side walls
	depth = lower[..., 1]
	assert depth[inside].max() > 0.95 and depth[inside].min() < 0.55
	# albedo tone spans the stone's two colours
	tone = lower[..., 0]
	assert 0.15 < tone[inside].mean() < 0.85 and tone[inside].max() > 0.8
	# the mask reads like the other shapes (green < 127 inside) so the bakery can find the ink span
	shape = image_array(first['shape'])
	assert (shape[..., 1] < 127).mean() > 0.05 and (shape[..., 1] < 127).mean() < 0.6
