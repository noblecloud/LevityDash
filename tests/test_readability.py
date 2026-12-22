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


def test_dark_text_over_dark_sky_wants_a_light_halo():
	tone, strength = readability.halo(0.1, readability.measure(picture(0.15)))
	assert tone == 'light' and strength > 0.9


def test_halo_grows_smoothly_and_in_steps():
	steps = [readability.halo(1.0, readability.Levels(luma=l))[1] for l in np.linspace(0.3, 1.0, 15)]
	assert steps == sorted(steps) and all(abs(s * 10 - round(s * 10)) < 1e-6 for s in steps)


def test_no_backdrop_means_no_halo():
	assert readability.halo(0.5, None)[1] == 0.0


def test_readable_is_a_text_effect():
	effect = text_effect.parse('readable')
	assert effect.style == 'readable' and effect.depth == text_effect.DEFAULT_DEPTH['readable']
	assert text_effect.parse({'style': 'readable', 'depth': 0.1, 'color': '#123'}).depth == 0.1
