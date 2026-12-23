"""`lib/ui/readability`: what the sky behind a label needs, and the `readable` text effect's parse (Qt-free)."""
import numpy as np
import pytest

from LevityDash.lib.ui import readability, text_effect


def picture(value, size=(40, 60)):
	return np.full((*size, 3), value, np.float32)


def test_measure_reads_luma_and_brightness():
	levels = readability.measure(picture(0.8))
	assert levels.luma == pytest.approx(0.8, abs=1e-3) and levels.contrast < 1e-3 and levels.bright == 1.0
	assert readability.measure(picture(0.1)).bright == 0.0
	assert readability.measure(np.zeros((0, 5, 3))) is None


def test_measure_takes_bytes_and_alpha():
	rgba = np.full((10, 10, 4), 255, np.uint8)
	assert readability.measure(rgba).luma == pytest.approx(1.0, abs=1e-3)


def test_white_text_over_bright_sky_wants_a_dark_halo():
	tone, strength = readability.halo(1.0, readability.measure(picture(0.9)))
	assert tone == 'dark' and strength == 1.0


def test_white_text_over_dark_sky_wants_none():
	assert readability.halo(1.0, readability.measure(picture(0.1)))[1] == 0.0


def test_halo_grows_smoothly_and_in_steps():
	steps = [readability.halo(1.0, readability.Levels(luma=l))[1] for l in np.linspace(0.3, 1.0, 15)]
	assert steps == sorted(steps) and all(abs(s * 10 - round(s * 10)) < 1e-6 for s in steps)


def test_a_grey_label_over_a_mid_sky_is_lightened_not_haloed():
	tone, mix, halo = readability.adapt(0.55, readability.Levels(luma=0.40))
	assert tone == 'light' and 0.4 < mix < 0.8 and halo == 0.0


def test_a_label_that_already_reads_is_left_alone():
	assert readability.adapt(1.0, readability.Levels(luma=0.1)) == ('light', 0.0, 0.0)
	assert readability.adapt(0.1, readability.Levels(luma=0.9)) == ('dark', 0.0, 0.0)


def test_over_a_light_sky_the_ink_goes_dark():
	tone, mix, halo = readability.adapt(0.6, readability.Levels(luma=0.85))
	assert tone == "dark" and mix > 0.2


def test_the_halo_is_only_a_fallback_for_the_mid_greys():
	assert readability.adapt(0.2, readability.Levels(luma=0.5))[2] == 0.0   # darkening the ink is enough
	assert max(readability.adapt(0.5, readability.Levels(luma=l))[2] for l in np.linspace(0, 1, 21)) <= readability.HALO_MAX


def test_adapt_moves_in_steps_and_never_past_one():
	for ink in np.linspace(0, 1, 11):
		for luma in np.linspace(0, 1, 11):
			tone, mix, halo = readability.adapt(float(ink), readability.Levels(luma=float(luma)))
			assert 0.0 <= mix <= 1.0 and 0.0 <= halo <= readability.HALO_MAX + 1e-9
			assert abs(mix * 10 - round(mix * 10)) < 1e-6


def test_no_backdrop_means_no_halo():
	assert readability.halo(0.5, None)[1] == 0.0 and readability.adapt(0.5, None) == ('light', 0.0, 0.0)


def test_readable_is_a_text_effect():
	effect = text_effect.parse('readable')
	assert effect.style == 'readable' and effect.depth == text_effect.DEFAULT_DEPTH['readable']
	assert text_effect.parse({'style': 'readable', 'depth': 0.1, 'color': '#123'}).depth == 0.1


def test_haze_share_counts_partly_cloudy_and_rim_goes_even():
	from LevityDash.lib import light
	light.setSky(700, 100, 5); clear = light.hazeShare()
	light.setSky(220, 230, 55); partly = light.hazeShare()
	light.setSky(40, 230, 95); over = light.hazeShare()
	light.setSky(None, None, None)
	assert clear == 0.0 and 0.4 < partly < 0.9 and over > 0.95
	import numpy as np
	from LevityDash.lib.ui import glass
	ground = np.full((200, 300, 3), 0.5, np.float32)
	one = glass.render(ground, 20, 20, 160, 120, 30, glass.Glass(style='liquid'), True)
	even = glass.render(ground, 20, 20, 160, 120, 30, glass.Glass(style='liquid', even=0.85), True)
	assert float(np.abs(one - even).max()) > 0.02
