"""`lib/atmosphere.py`: the physical sun and dome colour the cloud shader mirrors (our own single-scattering model after Bruneton and Neyret 2008 and Hillaire 2020, see the module)."""
import math

import pytest

from LevityDash.lib import atmosphere as A


def lum(c):
	return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def test_clear_sky_high_sun_is_near_the_old_tint():
	"""Above the horizon, clear: the sun is almost white-yellow and as bright as before (old `sunTint` (1, .95, .86))."""
	r, g, b = A.sunlight(60.0, 4.0)
	assert 0.95 < max(r, g, b) < 1.1
	assert 0.9 < g / r < 1.0 and 0.8 < b / r < 0.97


def test_reproduces_the_reference_constants():
	assert max(A.transmittance(0.0, 1.0)) == pytest.approx(A.SUN_WHITE, abs=2e-4)
	assert A.transmittance(0.0, 1.0) == pytest.approx((0.9416, 0.8697, 0.7675), abs=5e-4)
	raw = A.skylight(60.0)
	assert 0.2126 * raw[0] + 0.7152 * raw[1] + 0.0722 * raw[2] == pytest.approx(0.632, abs=2e-3)   # the gain's calibration


def test_rayleigh_follows_the_wavelength_law_and_the_published_values():
	ratio = [A.RAYLEIGH[1] / b for b in A.RAYLEIGH]
	for r, w in zip(ratio, A.WAVELENGTHS):
		assert r == pytest.approx((w / 550.0) ** 4, rel=2e-3)
	assert A.RAYLEIGH == pytest.approx((5.8e-3, 13.5e-3, 33.1e-3), rel=0.02)   # Hillaire 2020 / Bruneton 2008
	# the first-principles value at 550 nm (n - 1 = 2.93e-4, N = 2.55e25 /m^3, King factor 1.05) is within 10% of the one we use
	n1, N, lam, king = 2.93e-4, 2.55e25, 550e-9, 1.05
	first = 8 * math.pi ** 3 * (2 * n1) ** 2 / (3 * N * lam ** 4) * king * 1000.0   # per km
	assert A.RAYLEIGH[1] == pytest.approx(first, rel=0.1)


def test_optical_depth_up_through_the_air_is_the_column_mass():
	"""Straight up from the ground the Rayleigh optical depth is beta_R * H_R (the exponential's integral, the top is far above 8 km) plus the Mie and ozone columns."""
	od = A.opticalDepth(0.0, 1.0, steps=400)
	for c in range(3):
		expect = A.RAYLEIGH[c] * A.RAYLEIGH_H + A.MIE_EXTINCT * A.MIE_H + A.OZONE[c] * A.OZONE_HALF   # the tent's area is its peak times its half width
		assert od[c] == pytest.approx(expect, rel=0.01)


def test_reddening_is_monotonic_as_the_sun_sinks():
	last = None
	for alt in (80, 60, 40, 25, 15, 10, 6, 3, 1, 0):
		r, g, b = A.sunlight(float(alt), 4.0)
		ratio = (b / r, g / r)
		assert last is None or (ratio[0] < last[0] and ratio[1] < last[1])
		last = ratio
	assert last[0] < 0.2  # a sun on the horizon is orange-red


def test_still_lit_from_four_km_below_the_horizon_and_dark_at_minus_eighteen():
	lit = A.sunlight(-3.0, 4.0)
	assert lit[0] > 0.01 and lit[0] > 5 * lit[2]   # red light from below, no blue
	assert A.sunlight(-8.0, 4.0) == (0.0, 0.0, 0.0)  # the Earth's limb hides it from 4 km by then
	assert max(A.sunlight(-18.0, 9.0)) == 0.0
	assert max(A.skylight(-18.0)) < 1e-6   # night: only the glow of the ground, moon and stars (added by the host) is left


def test_a_high_layer_keeps_the_sun_longer():
	assert max(A.sunlight(-3.0, 9.0)) > max(A.sunlight(-3.0, 4.0)) > max(A.sunlight(-3.0, 1.5))


def test_ambient_is_blue_by_day_and_fades_through_twilight():
	day = A.skylight(60.0)
	assert day[2] > day[1] > day[0]
	assert day == pytest.approx(A.SKY_WHITE, abs=2e-3)
	assert 0.35 < lum(day) < 0.75   # about the old `ambTop`, (0.52, 0.64, 0.88)
	last = 1e9
	for alt in (30, 10, 3, 0, -3, -6, -9, -12, -18):
		now = lum(A.skylight(float(alt)))
		assert now < last
		last = now
	assert lum(A.skylight(-12.0)) < 0.01 * lum(day)


def test_haze_dims_the_sun_and_is_grey():
	"""Mie scattering takes light of every colour alike: a hazier sky dims the sun and leaves its hue."""
	clear, hazy = A.sunlight(5.0, 0.0, turb=0.5), A.sunlight(5.0, 0.0, turb=6.0)
	assert max(hazy) < 0.9 * max(clear)
	assert hazy[2] / hazy[0] == pytest.approx(clear[2] / clear[0], rel=0.1)


def test_step_count_converges():
	for sun in (30.0, 3.0, -1.0):
		mu = A.elevationSine(sun)
		coarse, fine = A.transmittance(4.0, mu, steps=16), A.transmittance(4.0, mu, steps=400)
		for c, f in zip(coarse, fine):
			assert c == pytest.approx(f, rel=0.12, abs=2e-3)


def test_wind_packing_round_trips_and_is_off_at_zero():
	for angle in (-7.8, -6.283185307179586, -1.5, 0.0, 3.0, 7.8):
		assert A.packWind(angle, 0.0) == angle   # off: the shader's data stays as it was
		for strength in (0.1, 0.5, 1.0):
			packed = A.packWind(angle, strength)
			back, s = A.unpackWind(packed)
			assert back == pytest.approx(angle, abs=2e-5) and s == pytest.approx(strength)
			assert math.cos(packed) == pytest.approx(math.cos(angle), abs=1e-6)
