"""Thermal goo (`lib/ui/thermal.py`, `thermal_overlay.py`): the mapping from a temperature to a look."""
import dataclasses

import numpy as np
import pytest

from LevityDash.lib.ui import text_effect, thermal, thermal_overlay
from LevityDash.lib.ui.thermal import ThermalSpec, apply, baseOf, heat, parse, resolve, temperatureColour

LOW, HIGH = 12.0, 22.0   # the app's own comfort band


def test_heat_is_zero_in_the_comfort_band_and_anchored_at_the_thresholds():
	spec = ThermalSpec()
	for t in (12.0, 17.0, 22.0):
		assert heat(spec, t, LOW, HIGH) == 0.0
	assert heat(spec, HIGH + spec.hotAbove, LOW, HIGH) == pytest.approx(1.0)
	assert heat(spec, LOW - spec.coldBelow, LOW, HIGH) == pytest.approx(-1.0)
	assert heat(spec, 100, LOW, HIGH) == 1.0 and heat(spec, -80, LOW, HIGH) == -1.0


@pytest.mark.parametrize('softness', [0.0, 0.5, 1.0])
@pytest.mark.parametrize('curve', [0.6, 1.0, 2.0])
def test_heat_never_decreases_with_the_temperature(softness, curve):
	spec = ThermalSpec(softness=softness, curve=curve)
	temps = np.linspace(-40, 60, 401)
	h = heat(spec, temps, LOW, HIGH)
	assert np.all(np.diff(h) >= -1e-12) and h.min() >= -1 and h.max() <= 1


def test_heat_follows_a_moved_comfort_band_and_the_spec_override():
	assert heat(ThermalSpec(), 30, 12, 22) > 0 and heat(ThermalSpec(), 30, 12, 34) == 0
	assert heat(ThermalSpec(comfortLow=0, comfortHigh=10), 12) > 0
	with pytest.raises(ValueError):
		heat(ThermalSpec(), 20, 26, 18)


def test_the_comfort_band_is_the_apps_own():
	from LevityDash.lib.ui.colors import comfort
	assert thermal.comfortBand() == (comfort.DEFAULT_LOW, comfort.DEFAULT_HIGH)


def test_a_comfortable_temperature_changes_nothing():
	r = resolve(ThermalSpec(), 17, LOW, HIGH)
	assert r.neutral and r.overrides == {} and r.overlay == {} and r.motion == {} and r.solid is None
	effect = text_effect.TextEffect('goo')
	assert apply(effect, r) is effect


def test_hot_is_smooth_wax_and_has_no_texture():
	hot = resolve(ThermalSpec(), 45, LOW, HIGH)
	assert 'frost' not in hot.overlay and hot.solid is None         # no crust, no frost: the goo's own surface
	assert hot.overlay['gradient'] and hot.overrides['gloss'] > 0 and hot.motion['wobble'] > 0


def test_hotter_is_stickier():
	spec = ThermalSpec()
	rs = [resolve(spec, t, LOW, HIGH, base={'spread': 0.015}).overrides for t in (24, 30, 36, 44)]
	for key in ('spread', 'liquidity', 'viscosity'):
		values = [r[key] for r in rs]
		assert values == sorted(values) and values[0] < values[-1], key
	assert rs[-1]['spread'] > 0.015 * 1.5


def test_colder_is_less_merged_and_the_goo_fades_out_into_a_solid_bevel():
	spec = ThermalSpec()
	rs = [resolve(spec, t, LOW, HIGH, base={'spread': 0.015, 'liquidity': 0.5, 'viscosity': 0.5}) for t in (10, 5, 0, -5)]
	goo = [r for r in rs if r.solid is None]
	assert goo, 'a mildly cold temperature is still goo'
	for key in ('spread', 'liquidity', 'viscosity'):
		values = [r.overrides[key] for r in goo]
		assert values == sorted(values, reverse=True) and values[-1] < values[0], key
	cold = resolve(spec, -20, LOW, HIGH)
	assert cold.solid is not None and cold.solid['spread'] == 0.0 and cold.motion == {}      # no goo at full cold
	assert cold.overlay['frost']['amount'] > 0 and cold.overlay['gradient']
	effect = text_effect.TextEffect('goo', spread=0.015, depth=0.015)
	solid = apply(effect, cold)
	assert solid.style == 'bevel' and solid.thermal is None and solid.spread == 0.0


def test_near_comfort_the_ink_is_the_apps_temperature_scale():
	# a little way out of the band the colour is the scale's, so it matches a gauge or a graph line of that temperature
	for t in (24.0, 9.0):
		r = resolve(ThermalSpec(paletteReach=1.0), t, LOW, HIGH, ink='#fbf7ec')
		stops = [c for _, c in r.overlay['gradient']['stops']]
		assert len(set(map(tuple, np.round(stops, 3)))) > 1
		scale = temperatureColour(t, LOW, HIGH)
		assert np.abs(np.array(stops[1]) - scale).max() < 0.35
	# the same stops the dashboards' `$temperature` has: the preset's, at its own comfort band
	assert thermal.rgbToHex(temperatureColour(-10, LOW, HIGH)) == '#94b7ff'
	assert thermal.rgbToHex(temperatureColour(28, LOW, HIGH)) == '#ffb75d'
	assert thermal.rgbToHex(temperatureColour(22, LOW, HIGH)) == '#fffefa'


def test_the_scale_follows_a_moved_comfort_band_like_a_gradient_does():
	from LevityDash.lib.ui.colors import comfort
	# a stop 6 degrees over the built-in high is 6 over a high of 30
	assert thermal.rgbToHex(temperatureColour(30 + 6, 18, 30)) == thermal.rgbToHex(temperatureColour(22 + 6, comfort.DEFAULT_LOW, comfort.DEFAULT_HIGH))


def _hue(rgb):
	import colorsys
	return colorsys.rgb_to_hsv(*rgb)[0] * 360


def test_the_hot_end_is_lava_and_the_cold_end_is_ice_never_pink_purple():
	spec = ThermalSpec()
	for t in (30, 38, 45, 60):
		for _, c in resolve(spec, t, LOW, HIGH).overlay['gradient']['stops']:
			assert 0 <= _hue(c) <= 52 or _hue(c) >= 350, (t, c)        # red through yellow-orange
			assert c[0] >= c[2] and c[0] > 0.5, (t, c)
	for t in (-4, -12, -20, -40):
		for _, c in resolve(spec, t, LOW, HIGH).overlay['gradient']['stops']:
			assert 200 <= _hue(c) <= 225, (t, c)                          # blue, no purple, no cyan-green
			assert c[2] >= c[1] >= c[0] - 1e-6


def test_each_glyph_carries_a_gradient_hot_core_and_pale_ice_top():
	hot = resolve(ThermalSpec(), 45, LOW, HIGH).overlay['gradient']
	cold = resolve(ThermalSpec(), -20, LOW, HIGH).overlay['gradient']
	lum = lambda c: 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
	assert hot['stops'][2][1] != hot['stops'][0][1] and lum(hot['stops'][2][1]) > lum(hot['stops'][0][1])      # the core is brighter than the edge
	assert lum(cold['stops'][2][1]) > lum(cold['stops'][0][1])                                                   # pale top, deep bottom
	blob = _blob()
	for g in (hot, cold):
		q = thermal_overlay.gradient(blob, 90.0, g)
		assert q.shape == blob.shape and 0 <= q.min() and q.max() <= 1 and q[blob > 0.5].std() > 0.05            # not flat
	rgb = thermal_overlay.base(blob, 90.0, {'gradient': hot})
	assert rgb.shape == blob.shape + (3,) and rgb[blob > 0.5].std(axis=0).max() > 0.05
	assert thermal_overlay.base(blob, 90.0, {}) is None


def test_the_gradient_direction_is_a_knob():
	blob = _blob()
	g = resolve(ThermalSpec(waxAngle=270.0, waxInside=0.0), 45, LOW, HIGH).overlay['gradient']
	below = thermal_overlay.gradient(blob, 90.0, g)
	g = resolve(ThermalSpec(waxAngle=90.0, waxInside=0.0), 45, LOW, HIGH).overlay['gradient']
	above = thermal_overlay.gradient(blob, 90.0, g)
	ys, xs = np.nonzero(blob > 0.5)
	top, bottom = (blob > 0.5) & (np.mgrid[0:140, 0:260][0] < 50), (blob > 0.5) & (np.mgrid[0:140, 0:260][0] > 90)
	assert below[bottom].mean() > below[top].mean() and above[top].mean() > above[bottom].mean()


def test_roundness_follows_the_temperature_between_sharp_cold_and_round_hot():
	spec = ThermalSpec()
	assert resolve(spec, 17, LOW, HIGH, rond=100).rond is None                   # comfort: the label's own, untouched
	cold = [resolve(spec, t, LOW, HIGH, rond=100).rond for t in (10, 4, -4, -20)]
	assert cold == sorted(cold, reverse=True) and cold[-1] == spec.rondCold == 0.0 and cold[0] < 100
	hot = [resolve(spec, t, LOW, HIGH, rond=60).rond for t in (24, 32, 45)]
	assert hot == sorted(hot) and hot[-1] == spec.rondHot == 100.0 and hot[0] > 60
	custom = ThermalSpec(rondCold=20.0, rondHot=80.0, rondOwn=50.0)
	assert resolve(custom, -30, LOW, HIGH).rond == 20.0 and resolve(custom, 50, LOW, HIGH).rond == 80.0


def test_weight_follows_the_temperature_thin_cold_own_at_comfort_heaviest_hot():
	spec = ThermalSpec()
	assert resolve(spec, 17, LOW, HIGH, wght=700).axes is None                    # comfort: nothing changes
	cold = [resolve(spec, t, LOW, HIGH, wght=700).wght for t in (10, 4, -4, -20)]
	assert cold == sorted(cold, reverse=True) and cold[-1] == spec.wghtCold == 560.0 and cold[0] < 700
	hot = [resolve(spec, t, LOW, HIGH, wght=700).wght for t in (24, 32, 45)]
	assert hot == sorted(hot) and hot[-1] == spec.wghtHot == 900.0 and hot[0] > 700
	assert resolve(spec, 45, LOW, HIGH).wght == 900.0 and resolve(spec, -30, LOW, HIGH).wght == 560.0   # own: 400 when none is given
	custom = ThermalSpec(wghtCold=300.0, wghtHot=800.0, wghtOwn=600.0)
	assert resolve(custom, -30, LOW, HIGH, wght=100).wght == 300.0 and resolve(custom, 50, LOW, HIGH, wght=900).wght == 800.0


def test_wght_knobs_are_in_the_mapping_of_kebab_keys_and_the_shape_group():
	from LevityDash.lib.ui import thermal
	assert {'wght-cold', 'wght-hot', 'wght-own', 'wght-reach', 'rond-cold'} <= set(thermal.KEBAB.values())
	assert {'wghtCold', 'wghtHot', 'wghtOwn', 'wghtReach', 'rondCold'} <= {f.name for f in thermal.groups()['Shape']}


def test_the_lava_arrives_gradually_amber_at_29_full_at_45():
	def core(t):
		g = resolve(ThermalSpec(), t, LOW, HIGH, ink='#fbf7ec').overlay['gradient']['stops'][1][1]
		return g
	a29, a45 = core(29), core(45)
	assert a29[1] > a45[1] + 0.1                              # 29 has more green (amber) than the red-orange at 45
	assert resolve(ThermalSpec(), 29, LOW, HIGH).heat < 0.5 and resolve(ThermalSpec(), 29, LOW, HIGH).overrides['spread'] < resolve(ThermalSpec(), 45, LOW, HIGH).overrides['spread']


def test_colour_amount_zero_keeps_the_labels_ink_at_the_palette_stops():
	r = resolve(ThermalSpec(colourAmount=0.0), 40, LOW, HIGH, ink='#fbf7ec')
	assert r.overrides['ink'] == '#fbf7ec'


def test_resolve_is_pure_and_scales_from_the_goos_own_values():
	a = resolve(ThermalSpec(), 40, LOW, HIGH, base={'spread': 0.015})
	b = resolve(ThermalSpec(), 40, LOW, HIGH, base={'spread': 0.015})
	assert a == b and a.overrides['spread'] > 0.015
	effect = text_effect.TextEffect('goo', spread=0.015, depth=0.015)
	derived = apply(effect, resolve(ThermalSpec(), 40, LOW, HIGH, base=baseOf(effect)))
	assert derived.spread == a.overrides['spread'] and derived.tone == a.overrides['tone']


# -- the `thermal:` key --

def test_parse_accepts_a_temperature_and_overrides_and_encodes_back():
	setting = parse({'temperature': '88°F', 'hot-above': 12, 'frost-tint': '#fff', 'solid-at': 0.5})
	assert setting.temperature == pytest.approx(31.111, abs=1e-3)
	assert setting.spec.hotAbove == 12 and setting.spec.solidAt == 0.5
	again = parse(setting.encode())
	assert again.spec == setting.spec and again.temperature == pytest.approx(setting.temperature, abs=0.01)


@pytest.mark.parametrize('written', [{}, {'solid-at': 0.5}, {'temperature': 'value'}, {'temperature': 'auto'}])
def test_parse_without_a_number_follows_the_labels_own_reading(written):
	setting = parse(written)
	assert setting.follow and setting.encode()['temperature'] == 'value'


@pytest.mark.parametrize('bad', [
	{'temperature': 30, 'bogus': 1}, {'temperature': 'environment.temperature'}, {'temperature': True},
	{'temperature': 30, 'solid-at': 3}, {'temperature': 30, 'seed': 2.5}, {'temperature': 30, 'frost-tint': 'blue'},
	{'temperature': 30, 'crust-coverage': 0.5}, {'temperature': 30, 'ink': {0: '#fff'}},
	{'temperature': 30, 'comfort-low': 30, 'comfort-high': 20}, {'temperature': 300}, 'hot',
])
def test_parse_rejects_what_it_cannot_use(bad):
	with pytest.raises(ValueError):
		parse(bad)


def test_the_goo_effect_takes_a_thermal_key_and_only_on_goo():
	effect = text_effect.parse({'style': 'goo', 'spread': 0.015, 'thermal': {'temperature': 33}})
	assert effect.thermal.temperature == 33
	assert text_effect.parse(effect.encode()) == effect
	with pytest.raises(ValueError):
		text_effect.parse({'style': 'bevel', 'thermal': {'temperature': 33}})
	with pytest.raises(ValueError):
		text_effect.parse({'style': 'goo', 'thermal': {'temperature': 33, 'solid-at': 7}})
	assert 'thermal' in text_effect._KEYS


def test_a_goo_without_thermal_is_exactly_what_it_was():
	plain = text_effect.parse({'style': 'goo', 'spread': 0.015, 'rim': 0.1})
	assert plain.thermal is None and 'thermal' not in plain.encode()
	assert [f.name for f in dataclasses.fields(plain)].count('thermal') == 1
	assert text_effect.parse('goo') == text_effect.TextEffect('goo')


def test_every_spec_field_has_the_metadata_a_ui_needs():
	groups = thermal.groups()
	assert set(groups) == set(thermal.GROUPS) and all(groups.values())
	for f in dataclasses.fields(ThermalSpec):
		meta = f.metadata
		assert {'label', 'group', 'min', 'max', 'step', 'kind'} <= set(meta), f.name
		assert meta['group'] in thermal.GROUPS and meta['kind'] in ('float', 'int', 'optfloat', 'colour')
		if meta['kind'] in ('float', 'int'):
			assert meta['min'] <= f.default <= meta['max'], f.name


def test_no_dead_knobs_are_left():
	names = {f.name for f in dataclasses.fields(ThermalSpec)}
	assert not {n for n in names if any(w in n.lower() for w in ('crust', 'crack', 'crystal', 'ember', 'rime', 'flow'))}


# -- the frosted sheen --

def _blob():
	y, x = np.mgrid[0:140, 0:260]
	return (((x - 130) / 90.0) ** 2 + ((y - 70) / 36.0) ** 2 < 1).astype(np.float32)


def test_the_sheen_is_deterministic_for_a_seed_stays_inside_the_letters_and_gathers_at_the_edge():
	blob, rgb = _blob(), np.full((140, 260, 3), 0.55, np.float32)

	def run(seed):
		overlay = resolve(ThermalSpec(seed=seed), -20, LOW, HIGH).overlay
		return thermal_overlay.paint(rgb.copy(), blob, 90.0, overlay), thermal_overlay.layer(blob, 90.0, overlay)

	(a, la), (b, lb), (c, lc) = run(3), run(3), run(4)
	assert np.array_equal(a, b) and np.array_equal(la, lb) and not np.array_equal(a, c)
	assert not np.array_equal(a, rgb) and a.min() >= 0 and a.max() <= 1
	assert la[..., 3][blob < 0.5].max() == 0                        # nothing outside the letters
	edge = la[..., 3][(blob > 0.5) & (np.hypot((np.mgrid[0:140, 0:260][1] - 130) / 90.0, (np.mgrid[0:140, 0:260][0] - 70) / 36.0) > 0.9)]
	middle = la[..., 3][(blob > 0.5) & (np.hypot((np.mgrid[0:140, 0:260][1] - 130) / 90.0, (np.mgrid[0:140, 0:260][0] - 70) / 36.0) < 0.4)]
	assert edge.mean() > middle.mean() > 0


def test_no_frost_means_no_sheen():
	assert thermal_overlay.layer(_blob(), 90.0, {}) is None
	rgb = np.full((140, 260, 3), 0.5, np.float32)
	assert thermal_overlay.paint(rgb, _blob(), 90.0, {}) is rgb


# -- the cut ice --

def test_the_ice_is_a_hard_chamfer_a_lit_facet_and_a_dark_one():
	blob = _blob()
	res = resolve(ThermalSpec(), -25, LOW, HIGH)
	px = 90.0
	hard = thermal_overlay.ice(blob, px, res.overlay, res.solid)
	assert hard.shape == blob.shape + (4,) and np.array_equal(hard[..., 3], blob)       # alpha is the letters'
	assert hard[..., 3][blob < 0.5].max() == 0 and not np.array_equal(hard, thermal_overlay.ice(blob, px, res.overlay, {**res.solid, 'hardness': 0.0}))
	rgb = hard[..., :3] / np.maximum(blob, 1e-6)[..., None]
	lum = rgb @ np.array([0.2126, 0.7152, 0.0722])
	Y, X = np.mgrid[0:140, 0:260]
	nearEdge = (blob > 0.99) & (np.hypot((X - 130) / 90.0, (Y - 70) / 36.0) > 0.93) & (np.hypot((X - 130) / 90.0, (Y - 70) / 36.0) < 0.97)
	upLeft = nearEdge & (X < 130) & (Y < 70)
	downRight = nearEdge & (X > 130) & (Y > 70)
	assert lum[upLeft].mean() > lum[downRight].mean() + 0.2          # the lit edge is bright, the opposite one dark
	# crisp: across the chamfer's inner edge the colour steps in about a pixel, with no wide ramp
	row = lum[70, 130 + 20:130 + 90]
	assert np.abs(np.diff(row)).max() > 3 * np.abs(np.diff(row)).mean()


def test_a_softer_bevel_has_softer_edges_and_the_light_angle_is_a_knob():
	blob = _blob()
	res = resolve(ThermalSpec(), -25, LOW, HIGH)
	sharp = thermal_overlay.ice(blob, 90.0, res.overlay, res.solid)
	soft = thermal_overlay.ice(blob, 90.0, res.overlay, {**res.solid, 'spread': 0.04})
	other = thermal_overlay.ice(blob, 90.0, res.overlay, {**res.solid, 'angle': 305.0})
	edges = lambda a: np.abs(np.diff(a[..., :3].sum(axis=-1), axis=1)).max()
	assert edges(soft) < edges(sharp)
	assert not np.array_equal(sharp, other)
