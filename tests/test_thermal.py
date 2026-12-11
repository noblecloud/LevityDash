"""Thermal goo (`lib/ui/thermal.py`, `thermal_overlay.py`): the mapping from a temperature to a look. Qt-free."""
import dataclasses

import numpy as np
import pytest

from LevityDash.lib.ui import text_effect, thermal, thermal_overlay
from LevityDash.lib.ui.thermal import ThermalSpec, apply, baseOf, gradient, heat, parse, resolve

LOW, HIGH = 18.0, 26.0


def test_heat_is_zero_in_the_comfort_band_and_anchored_at_the_thresholds():
	spec = ThermalSpec()
	for t in (18.0, 20.0, 22.0, 26.0):
		assert heat(spec, t, LOW, HIGH) == 0.0
	assert heat(spec, HIGH + spec.lavaAbove, LOW, HIGH) == pytest.approx(1.0)
	assert heat(spec, LOW - spec.frostBelow, LOW, HIGH) == pytest.approx(-1.0)
	assert heat(spec, 100, LOW, HIGH) == 1.0 and heat(spec, -80, LOW, HIGH) == -1.0


@pytest.mark.parametrize('softness', [0.0, 0.5, 1.0])
@pytest.mark.parametrize('curve', [0.6, 1.0, 2.0])
def test_heat_never_decreases_with_the_temperature(softness, curve):
	spec = ThermalSpec(softness=softness, curve=curve)
	temps = np.linspace(-40, 60, 401)
	h = heat(spec, temps, LOW, HIGH)
	assert np.all(np.diff(h) >= -1e-12) and h.min() >= -1 and h.max() <= 1


def test_heat_follows_a_moved_comfort_band_and_the_spec_override():
	assert heat(ThermalSpec(), 30, 18, 26) > 0 and heat(ThermalSpec(), 30, 18, 34) == 0
	assert heat(ThermalSpec(comfortLow=0, comfortHigh=10), 12) > 0
	with pytest.raises(ValueError):
		heat(ThermalSpec(), 20, 26, 18)


def test_a_comfortable_temperature_changes_nothing():
	r = resolve(ThermalSpec(), 21, LOW, HIGH)
	assert r.neutral and r.overrides == {} and r.overlay == {} and r.motion == {}
	effect = text_effect.TextEffect('goo')
	assert apply(effect, r) is effect


def test_hot_is_lava_and_cold_is_frost():
	hot, cold = resolve(ThermalSpec(), 45, LOW, HIGH), resolve(ThermalSpec(), -20, LOW, HIGH)
	assert hot.overlay['crust'] and hot.overlay['halo'] and not hot.overlay['frost'] and not hot.overlay['crystals']
	assert cold.overlay['frost'] and cold.overlay['crystals']['count'] > 0 and not cold.overlay['crust']
	assert hot.overrides['spread'] > cold.overrides['spread']      # swollen against crisp
	assert hot.motion['wobble'] > cold.motion['wobble'] == 0.0     # lava churns, frost is still
	assert hot.overrides['coreAmount'] > 0 and cold.overrides['coreAmount'] > 0


def test_the_look_arrives_gradually():
	spec = ThermalSpec()
	amounts = [resolve(spec, t, LOW, HIGH).overrides['coreAmount'] for t in (27, 30, 34, 40)]
	assert amounts == sorted(amounts) and amounts[0] < amounts[-1]
	spreads = [resolve(spec, t, LOW, HIGH).overrides['spread'] for t in (27, 34, 44)]
	assert spreads == sorted(spreads)


def test_resolve_is_pure_and_scales_from_the_goos_own_values():
	a = resolve(ThermalSpec(), 40, LOW, HIGH, base={'spread': 0.015})
	b = resolve(ThermalSpec(), 40, LOW, HIGH, base={'spread': 0.015})
	assert a == b and a.overrides['spread'] > 0.015
	effect = text_effect.TextEffect('goo', spread=0.015, depth=0.015)
	derived = apply(effect, resolve(ThermalSpec(), 40, LOW, HIGH, base=baseOf(effect)))
	assert derived.spread == a.overrides['spread'] and derived.core is not None


def test_ink_stops_blend_in_oklab_and_none_keeps_the_ink():
	stops = ((-1.0, '#0000ff'), (0.0, None), (1.0, '#ff0000'))
	assert gradient(stops, 0.0, '#fbf7ec') == pytest.approx(thermal.hexToRgb('#fbf7ec'), abs=1e-6)
	assert thermal.rgbToHex(gradient(stops, 1.0)) == '#ff0000'
	mid = gradient(((0.0, '#0000ff'), (1.0, '#ffff00')), 0.5)
	srgbMid = (np.array(thermal.hexToRgb('#0000ff')) + np.array(thermal.hexToRgb('#ffff00'))) / 2
	assert not np.allclose(mid, srgbMid, atol=0.02)      # Oklab is not the sRGB average (that one is a grey)
	assert gradient(stops, np.array([-1.0, 0.0, 1.0])).shape == (3, 3)


# -- the `thermal:` key --

def test_parse_accepts_a_temperature_and_overrides_and_encodes_back():
	setting = parse({'temperature': '88°F', 'crust-coverage': 0.4, 'lava-above': 12, 'ink': {-1: '#fff', 0: None, 1: '#a00'}})
	assert setting.temperature == pytest.approx(31.111, abs=1e-3)
	assert setting.spec.crustCoverage == 0.4 and setting.spec.lavaAbove == 12 and setting.spec.ink[1] == (0.0, None)
	again = parse(setting.encode())
	assert again.spec == setting.spec and again.temperature == pytest.approx(setting.temperature, abs=0.01)


@pytest.mark.parametrize('bad', [
	{'temperature': 30, 'bogus': 1}, {'crust-coverage': 0.5}, {'temperature': 'environment.temperature'}, {'temperature': True},
	{'temperature': 30, 'crust-coverage': 3}, {'temperature': 30, 'crystal-count': 2.5}, {'temperature': 30, 'frost-tint': 'blue'},
	{'temperature': 30, 'ink': {5: '#fff'}}, {'temperature': 30, 'ink': {}}, {'temperature': 30, 'comfort-low': 30, 'comfort-high': 20},
	{'temperature': 300}, 'hot',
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
		text_effect.parse({'style': 'goo', 'thermal': {'temperature': 33, 'crust-coverage': 7}})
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
		assert meta['group'] in thermal.GROUPS and meta['kind'] in ('float', 'int', 'optfloat', 'colour', 'stops')
		if meta['kind'] in ('float', 'int'):
			assert meta['min'] <= f.default <= meta['max'], f.name


# -- the overlay --

def _blob():
	y, x = np.mgrid[0:140, 0:260]
	return (((x - 130) / 90.0) ** 2 + ((y - 70) / 36.0) ** 2 < 1).astype(np.float32)


@pytest.mark.parametrize('temp', [44, -20])
def test_the_overlay_is_deterministic_for_a_seed_and_differs_between_seeds(temp):
	blob, rgb = _blob(), np.full((140, 260, 3), 0.8, np.float32)
	body = np.zeros((140, 260, 4), np.float32)
	body[..., :3] = rgb * blob[..., None]
	body[..., 3] = blob

	def run(seed):
		r = resolve(ThermalSpec(seed=seed), temp, LOW, HIGH)
		out, post = thermal_overlay.paint(rgb.copy(), blob, 90.0, r.overlay, 0.0)
		return out, post(body)

	(a, pa), (b, pb), (c, pc) = run(3), run(3), run(4)
	assert np.array_equal(a, b) and np.array_equal(pa, pb)
	assert not np.array_equal(a, c) or not np.array_equal(pa, pc)
	assert not np.array_equal(a, rgb) and pa[..., 3][blob < 0.5].max() > 0   # it painted, and past the edge


def test_the_crust_loops_and_the_overlay_stays_inside_its_range():
	blob, rgb = _blob(), np.full((140, 260, 3), 0.8, np.float32)
	overlay = resolve(ThermalSpec(), 44, LOW, HIGH).overlay
	first = thermal_overlay.paint(rgb.copy(), blob, 90.0, overlay, 0.0)[0]
	wrapped = thermal_overlay.paint(rgb.copy(), blob, 90.0, overlay, 1.0)[0]
	middle = thermal_overlay.paint(rgb.copy(), blob, 90.0, overlay, 0.5)[0]
	assert np.allclose(first, wrapped, atol=1e-4) and not np.allclose(first, middle, atol=1e-3)
	assert first.min() >= 0 and first.max() <= 1
