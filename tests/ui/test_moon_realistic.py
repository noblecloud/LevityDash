"""`look: realistic` on the clock Moon: the photographic picture stands in for the flat paths and follows the settings."""
import numpy as np
import pytest

from LevityDash.lib import moonrealistic as mr
from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Stacks import Stack
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from tests.conftest import pump


def test_defaults_match_the_layout_tool_notes():
	look = mr.MoonLook()
	assert (look.brightness, look.contrast, look.warmth, look.softness, look.fade, look.earthshine, look.detail) == (1.0, 1.0, 0.0, 1.5, 0.7, 1.0, 1.0)


def test_a_full_moon_is_a_lit_disc_and_a_new_moon_is_nearly_empty():
	full, new = mr.sprite(40, 180), mr.sprite(40, 0)
	assert full[..., 3].astype(float).sum() > 0.9*np.pi*40**2*255
	assert new[..., 3].astype(float).sum() < 0.2*full[..., 3].astype(float).sum()


@pytest.mark.parametrize('phase, side', [(70, 1), (290, -1)])
def test_light_comes_from_the_sun_side(phase, side):
	"""Waxing: lit on the right at tilt 0. Waning: on the left."""
	pic = mr.sprite(40, phase)
	alpha = pic[..., 3].astype(float)
	mid = alpha.shape[1]//2
	right, left = alpha[:, mid:].sum(), alpha[:, :mid].sum()
	assert (right > left) == (side > 0)


def test_tilt_turns_the_light():
	"""A waxing quarter turned 90 degrees clockwise is lit from below."""
	alpha = mr.sprite(40, 90, tilt = 90)[..., 3].astype(float)
	mid = alpha.shape[0]//2
	assert alpha[mid:].sum() > 2*alpha[:mid].sum()


def test_settings_change_the_picture_and_stay_in_range():
	base = mr.sprite(30, 120)
	assert not np.array_equal(base, mr.sprite(30, 120, look = mr.MoonLook(brightness = 0.6)))
	assert mr.MoonLook(brightness = 99, softness = -4).clamped().brightness == 1.5
	assert mr.MoonLook(brightness = 99, softness = -4).clamped().softness == 0.0


def test_more_fade_shows_more_of_the_dark_edge():
	crisp = mr.sprite(40, 60, look = mr.MoonLook(fade = 0.3))[..., 3].astype(float).sum()
	soft = mr.sprite(40, 60, look = mr.MoonLook(fade = 1.2))[..., 3].astype(float).sum()
	assert soft < crisp  # a larger divisor lets less of the dim edge through as opaque


@pytest.fixture
def slot(dashboard):
	box = Panel(parent = dashboard.scene.base, geometry = {'x': '0%', 'y': '0%', 'width': '50%', 'height': '50%'})
	yield box
	if box.scene() is not None:
		box.scene().removeItem(box)


def moonOf(dashboard, slot, **state):
	slot.state = {'items': [{'type': 'stack', 'direction': 'Horizontal', 'spacing': '0px', 'items': [{'type': 'moon', 'glow': False, **state}]}]}
	stack = next(c for c in slot.childItems() if isinstance(c, Stack))
	pump(dashboard.app, 0.3)
	return next(c for c in stack.childPanels if type(c).__name__.endswith('Moon'))


def test_the_flat_look_is_the_default(dashboard, slot):
	moon = moonOf(dashboard, slot)
	assert moon.look == 'flat' and moon.moonPath.isVisible()


def test_realistic_replaces_the_flat_paths_and_paints(dashboard, slot):
	moon = moonOf(dashboard, slot, look = 'realistic', brightness = 1.2, fade = 0.9)
	assert moon.look == 'realistic'
	assert not moon.moonPath.isVisible() and not moon.moonFull.isVisible() and moon.moonReal.isVisible()
	assert moon.moonLook().brightness == 1.2 and moon.moonLook().fade == 0.9
	image = moon.moonReal.picture(1.0)
	assert image is not None and image.width() >= 2*moon.radius
	assert any(image.pixelColor(x, image.height()//2).alpha() for x in range(image.width()))

