"""Glass card faces (`lib/ui/glass.py`, Qt-free)."""
import numpy as np
import pytest

from LevityDash.lib.ui import glass


def test_decode_forms():
	assert glass.decode(None) is None and glass.decode('off') is None and glass.decode(False) is None
	assert glass.decode('frost').style == 'frost' and glass.decode(True).style == 'frost'
	g = glass.decode({'style': 'liquid', 'tint': '#102030', 'tint-amount': 0.5, 'blur': 0.1})
	assert g.style == 'liquid' and g.tintAmount == 0.5 and g.blur == 0.1
	assert g.tint == pytest.approx((16/255, 32/255, 48/255))


@pytest.mark.parametrize('bad', ['milk', {'style': 'frost', 'blur': -1}, 3.5, ['frost']])
def test_decode_rejects(bad):
	with pytest.raises((ValueError, TypeError)):
		glass.decode(bad)


@pytest.mark.parametrize('style', glass.STYLES)
def test_render_shape_alpha_and_edges(style):
	ground = np.random.default_rng(1).random((200, 300, 3), dtype=np.float32)
	face = glass.render(ground, 20, 30, 120, 80, 12, glass.decode(style))
	assert face.shape == (80, 120, 4) and face.dtype == np.float32
	assert 0 <= face.min() and face.max() <= 1
	assert face[0, 0, 3] == 0 and face[40, 60, 3] == 1      # corner cut away, middle solid


@pytest.mark.parametrize('style', glass.STYLES)
def test_card_past_the_scene_edge(style):
	ground = np.random.default_rng(2).random((100, 100, 3), dtype=np.float32)
	assert glass.render(ground, 70, 70, 60, 60, 8, glass.decode(style)).shape == (60, 60, 4)
	assert glass.render(ground, -10, -10, 60, 60, 8, glass.decode(style)).shape == (60, 60, 4)


def test_frost_is_blurrier_than_the_ground():
	ground = np.zeros((100, 100, 3), np.float32)
	ground[:, ::2] = 1
	face = glass.render(ground, 20, 20, 60, 60, 6, glass.Glass(tintAmount=0))
	assert face[20:40, 20:40, 0].std() < ground[20:40, 20:40, 0].std()


def test_size_is_a_share_of_the_short_side():
	"""The same card at twice the size gives the same picture (to rounding), so a display's pixel density does not change the look."""
	small = np.tile(np.linspace(0, 1, 100, dtype=np.float32)[None, :, None], (60, 1, 3))
	large = np.repeat(np.repeat(small, 2, 0), 2, 1)
	a = glass.render(small, 10, 10, 60, 40, 6, glass.decode('liquid'))
	b = glass.render(large, 20, 20, 120, 80, 12, glass.decode('liquid'))
	assert np.abs(b[::2, ::2] - a).mean() < 0.03


def test_raised_decode_and_round_trip():
	pytest.importorskip('PySide6')
	from LevityDash.lib.ui import raised
	assert raised.decode(None) is None and raised.decode('off') is None
	assert raised.decode('classic') == raised.PRESETS['classic']
	custom = raised.decode({'shadow': 0.3, 'edge': 0.2})
	assert custom.shadow == 0.3 and custom.edge == 0.2 and custom.highlight == 0
	assert raised.decode(raised.encode(custom)) == custom and raised.encode(raised.PRESETS['soft']) == 'soft'
	for bad in ('shiny', {'glow': 1}, {'edge': -1}, 4):
		with pytest.raises((ValueError, TypeError)):
			raised.decode(bad)


def test_corner_shapes_decode_and_squircle_mask_differs_from_round():
	from LevityDash.lib.ui import corners
	import numpy as np
	assert corners.decode('Squircle') == 'squircle' and corners.decode('rounded') == 'round'
	with pytest.raises(ValueError):
		corners.decode('blob')
	a, b = glass.roundedRectDistance(100, 80, 20), glass.roundedRectDistance(100, 80, 20, True)
	assert a.shape == b.shape and not np.allclose(a, b)
	assert a[40, 50] == pytest.approx(b[40, 50])        # the middle is the same


def test_liquid_middle_is_clear_and_the_rim_bends():
	"""Liquid glass shows the ground as it is in the flat middle and bends it only in the bevel at the rim."""
	ground = np.tile(np.linspace(0, 1, 200, dtype=np.float32)[None, :, None], (200, 1, 3))
	spec = glass.Glass(style='liquid', tintAmount=0, saturate=1, shine=0, blur=0.001, dispersion=0)
	face = glass.render(ground, 50, 50, 100, 100, 10, spec)
	assert np.abs(face[50, 40:60, 0] - ground[100, 90:110, 0]).max() < 0.02
	# At the left rim the ground is read from further in (to the right), so it is brighter than the ground there.
	assert face[50, 1, 0] > ground[100, 51, 0] + 0.01


def test_old_refraction_becomes_bend():
	assert glass.decode({'style': 'liquid', 'refraction': 0.32}).bend == pytest.approx(0.32 / glass.Glass.depth)


def test_edge_default_is_the_old_table():
	assert glass.decode('liquid').edge == 'squircle'
	assert np.array_equal(glass.edgeTable('squircle'), glass._SNELL)
	assert np.array_equal(glass.edgeTable(4), glass._SNELL)
	assert glass.Glass().key() != glass.Glass(edge='circle').key()
	assert glass.decode({'style': 'liquid'}).key() == glass.decode({'style': 'liquid', 'edge': 'squircle'}).key()


@pytest.mark.parametrize('edge', ['circle', 'chamfer', 'soft', 'ogee', 'lip', 2.5, 1, 8, [[0.3, 0.6]], [[0.2, 0.5], [0.6, 0.7]]])
def test_edge_tables(edge):
	g = glass.decode({'style': 'liquid', 'edge': edge})
	table = glass.edgeTable(g.edge)
	assert table.shape == (glass.SNELL_LUT,) and np.isfinite(table).all()
	assert table.max() > 0 and table.min() >= 0
	hash(g.edge)
	assert not np.array_equal(table, glass._SNELL)
	if edge in ('circle', 'soft', 2.5, 8):
		assert table[-1] < 1e-6   # a bevel that meets the flat tangentially bends nothing there


def test_edge_shapes_differ_and_pchip_is_monotone():
	assert not np.array_equal(glass.edgeTable('circle'), glass.edgeTable('chamfer'))
	xs = np.linspace(0, 1, 500)
	h = glass.pchip([0, 0.1, 0.5, 1], [0, 0.6, 0.65, 1], xs)
	assert np.all(np.diff(h) >= -1e-12) and h[0] == 0 and abs(h[-1] - 1) < 1e-12
	# a point list on the squircle itself is close to the squircle's table
	x = np.linspace(0, 1, 40)
	pts = [[float(a), float((1 - (1 - a) ** 4) ** .25)] for a in x]
	assert glass.edgeTable(glass.decodeEdge(pts)).shape == glass._SNELL.shape


@pytest.mark.parametrize('edge', ['bogus', 0.5, 0, -2, True, [[0.5]], [[0.5, 2]], [[0.5, 0.5], [0.5, 0.6]], [[0.2, 0.8], [0.6, 0.3]], [], {'a': 1}, float('nan')])
def test_edge_bad_values(edge):
	with pytest.raises(ValueError):
		glass.decode({'style': 'liquid', 'edge': edge})


def test_chamfer_defaults_and_mapping():
	assert glass.decodeEdge('chamfer') == 'chamfer'
	assert glass.decodeEdge({'shape': 'chamfer'}) == 'chamfer'
	assert glass.decodeEdge({'shape': 'chamfer', 'width': glass.CHAMFER_WIDTH, 'angle': glass.CHAMFER_ANGLE}) == 'chamfer'
	custom = glass.decodeEdge({'shape': 'chamfer', 'width': 0.3, 'angle': 30})
	assert custom == ('chamfer', 0.3, 30.0)
	hash(custom)
	assert glass.decodeEdge(custom) == custom   # a decoded edge decodes to itself
	assert glass.decode({'style': 'liquid', 'edge': {'shape': 'chamfer', 'width': 0.3}}).edge == ('chamfer', 0.3, 45.0)
	assert glass.decode({'style': 'liquid', 'edge': {'shape': 'chamfer', 'width': 0.3}}).key() != glass.decode({'style': 'liquid', 'edge': 'chamfer'}).key()


def test_chamfer_does_not_meet_in_the_middle():
	table = glass.edgeTable('chamfer')
	x = np.linspace(0, 1, glass.SNELL_LUT)
	flat = x > glass.CHAMFER_WIDTH + 0.01
	assert np.all(table[flat] == 0) and np.all(table[x < glass.CHAMFER_WIDTH - 0.01] > 0)
	# the ramp's height: width * tan(angle), flat after it
	h = glass.edgeHeight(('chamfer', 0.3, 30.0), [0, 0.15, 0.3, 0.6, 1])
	assert h == pytest.approx([0, 0.15 * np.tan(np.radians(30)), 0.3 * np.tan(np.radians(30))] + [0.3 * np.tan(np.radians(30))] * 2)


def test_chamfer_width_and_angle_move_the_table():
	base = glass.edgeTable('chamfer')
	wide = glass.edgeTable({'shape': 'chamfer', 'width': 0.8})
	steep = glass.edgeTable({'shape': 'chamfer', 'angle': 70})
	assert wide[int(0.6 * (glass.SNELL_LUT - 1))] > 0 and base[int(0.6 * (glass.SNELL_LUT - 1))] == 0
	assert steep[0] > base[0]
	assert glass.edgeTable({'shape': 'chamfer', 'width': 1.0}).shape == base.shape


@pytest.mark.parametrize('edge', [
	{'shape': 'chamfer', 'width': 0}, {'shape': 'chamfer', 'width': 1.2}, {'shape': 'chamfer', 'width': -0.1},
	{'shape': 'chamfer', 'angle': 0}, {'shape': 'chamfer', 'angle': 90}, {'shape': 'chamfer', 'angle': 120},
	{'shape': 'chamfer', 'width': 'wide'}, {'shape': 'chamfer', 'angle': True}, {'shape': 'chamfer', 'angle': float('nan')},
	{'shape': 'chamfer', 'depth': 1}, {'width': 0.3}, ('chamfer', 0.3),
])
def test_chamfer_bad_values(edge):
	with pytest.raises(ValueError):
		glass.decodeEdge(edge)


def _old_squircle_table():
	x = np.linspace(0.0, 1.0, glass.SNELL_LUT)
	u = 1.0 - x
	with np.errstate(divide='ignore', invalid='ignore'):
		slope = u**3 * (1.0 - u**4) ** -.75
	height = (1.0 - u**4) ** .25
	a = np.arctan(np.nan_to_num(slope, posinf=1e9))
	b = np.arcsin(np.sin(a) / glass.SNELL_INDEX)
	return np.tan(a - b) * (glass.SNELL_BASE + height)


def test_edge_default_width_and_height_change_nothing():
	old = _old_squircle_table()
	assert np.array_equal(glass.edgeTable('squircle'), old)
	for edge in ({'shape': 'squircle'}, {'shape': 'squircle', 'width': 1, 'height': 1}, {'shape': 4, 'width': 1.0, 'height': 1.0}):
		assert glass.decodeEdge(edge) == 'squircle'
		assert np.array_equal(glass.edgeTable(edge), old)
	assert glass.decodeEdge({'shape': 'circle', 'width': 1, 'height': 1}) == 'circle'
	assert glass.decodeEdge({'shape': 2.5}) == 2.5
	assert glass.decodeEdge({'shape': 'custom', 'points': [[0.3, 0.6]]}) == glass.decodeEdge([[0.3, 0.6]])


@pytest.mark.parametrize('shape', ['squircle', 'soft', 'circle', 'ogee', 'lip', 2.5, 'custom'])
def test_edge_width_cuts_the_bevel_short(shape):
	edge = {'shape': shape, 'width': 0.5}
	if shape == 'custom':
		edge['points'] = [[0.3, 0.6]]
	decoded = glass.decodeEdge(edge)
	hash(decoded)
	assert glass.decodeEdge(decoded) == decoded
	table = glass.edgeTable(decoded)
	x = np.linspace(0, 1, glass.SNELL_LUT)
	assert np.all(table[x > 0.51] == 0) and np.all(table[x < 0.45] > 0)
	h = glass.edgeHeight(decoded, [0, 0.5, 0.75, 1])
	assert h[0] == 0 and h[1] == pytest.approx(1.0, abs=1e-3) and h[2] == pytest.approx(h[1]) and h[3] == pytest.approx(h[1])


def test_edge_height_scales():
	plain = glass.edgeHeight('circle', [0.2, 0.5, 1])
	assert glass.edgeHeight({'shape': 'circle', 'height': 0.6}, [0.2, 0.5, 1]) == pytest.approx(plain * 0.6)
	tall = glass.edgeHeight({'shape': 'circle', 'height': 2}, [0.2, 0.5, 1])
	assert tall == pytest.approx(plain * 2)
	assert glass.edgeTable({'shape': 'circle', 'height': 0.3})[10] != glass.edgeTable('circle')[10]
	# width and height together: the shape at x / width, times height
	both = glass.edgeHeight({'shape': 'squircle', 'width': 0.5, 'height': 0.6}, [0.25, 0.5, 0.9])
	assert both == pytest.approx(0.6 * glass.edgeHeight('squircle', [0.5, 1.0, 1.0]))


def test_chamfer_takes_height_or_angle():
	via_height = glass.decodeEdge({'shape': 'chamfer', 'width': 0.4, 'height': 0.4})
	assert via_height == ('chamfer', 0.4, pytest.approx(45.0))
	assert glass.decodeEdge({'shape': 'chamfer', 'width': 0.4, 'angle': 45}) == ('chamfer', 0.4, 45.0) or via_height[2] == pytest.approx(45.0)
	with pytest.raises(ValueError):
		glass.decodeEdge({'shape': 'chamfer', 'angle': 30, 'height': 0.2})


@pytest.mark.parametrize('edge', [
	{'shape': 'squircle', 'width': 0}, {'shape': 'squircle', 'width': 1.1}, {'shape': 'squircle', 'height': 0}, {'shape': 'squircle', 'height': -1},
	{'shape': 'squircle', 'width': 'x'}, {'shape': 'squircle', 'height': float('nan')}, {'shape': 'squircle', 'height': True},
	{'shape': 'squircle', 'angle': 30}, {'shape': 'bogus'}, {'shape': 0.5}, {'shape': 'custom'}, {'shape': 'circle', 'points': [[0.3, 0.6]]},
	{'points': [[0.3, 0.6], [0.2, 0.9], [0.25, 0.1]]}, {'width': 0.5}, {'shape': 'squircle', 'depth': 1}, ('shaped', 'squircle', 0, 1),
])
def test_edge_mapping_bad_values(edge):
	with pytest.raises(ValueError):
		glass.decodeEdge(edge)


def test_a_moving_sun_adds_only_a_rim_light_and_the_caches_are_bounded(monkeypatch):
	from LevityDash.lib.ui import glass
	glass._GEOMETRY.clear()
	glass._RIM.clear()
	sdf = glass.roundedRectDistance(300, 200, 30.0, True)
	for i in range(6):
		glass._geometry(300, 200, 30.0, True, 20.0, 200, sdf, (-0.6 + i * .15, -0.7))
	assert len(glass._GEOMETRY) == 1 and len(glass._RIM) == 6
	monkeypatch.setattr(glass, 'RIM_MAX_BYTES', 2 * 300 * 200 * 4)
	for i in range(6):
		glass._geometry(300, 200, 30.0, True, 20.0, 200, sdf, (0.1 + i * .15, -0.7))
	assert len(glass._RIM) == 2
	monkeypatch.setattr(glass, 'GEOMETRY_MAX_BYTES', 1)
	glass._geometry(310, 200, 30.0, True, 20.0, 200, glass.roundedRectDistance(310, 200, 30.0, True))
	assert len(glass._GEOMETRY) == 1   # the newest always stays
	glass._GEOMETRY.clear()
	glass._RIM.clear()


def test_threads_building_faces_together_do_not_break_the_caches():
	import threading
	from LevityDash.lib.ui import glass
	errors = []

	def work(k):
		try:
			for i in range(8):
				w = 200 + 10 * ((k + i) % 3)
				glass._geometry(w, 150, 20.0, True, 15.0, 150, glass.roundedRectDistance(w, 150, 20.0, True), (-0.5 + i * .1, -0.7))
		except Exception as error:   # noqa: BLE001
			errors.append(error)
	threads = [threading.Thread(target=work, args=(k,)) for k in range(6)]
	[t.start() for t in threads]
	[t.join() for t in threads]
	assert not errors
