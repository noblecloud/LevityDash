"""Aurora haze: the spec, the sun-to-strength curve and the curtains (Qt-free parts)."""
import pytest

from LevityDash.lib.ui import aurora


def test_off_and_defaults():
	assert aurora.decode(None) is None and aurora.decode(False) is None
	spec = aurora.decode(True)
	assert (spec.start, spec.full) == (-12.0, -18.0) and 0 < spec.strength <= 1 and spec.colors is None
	assert aurora.decode({'colors': 'rose'}).colors == ('rose',)


@pytest.mark.parametrize('bad', ['yes', {'speed': 1}, {'sun': [-18, -12]}, {'sun': 3}, {'strength': 2}, {'colors': ['plaid']}])
def test_bad_specs_say_why(bad):
	with pytest.raises(aurora.AuroraError):
		aurora.decode(bad)


def test_level_follows_the_sun():
	spec = aurora.decode({'strength': 0.8})
	assert aurora.level(spec, 30) == 0 and aurora.level(spec, -12) == 0
	assert aurora.level(spec, None) == 0 and aurora.level(spec, float('nan')) == 0
	assert 0 < aurora.level(spec, -15) < 0.8
	assert aurora.level(spec, -18) == pytest.approx(0.8) == aurora.level(spec, -60)


def test_curtains_are_still_premultiplied_and_vary_by_night():
	a = aurora.curtains(240, 48, night=1, phase=0.2)
	assert a.shape == (48, 240, 4) and a[..., 3].max() > 150
	assert (a[..., :3] <= a[..., 3:4]).all()
	assert (aurora.curtains(240, 48, night=1, phase=0.2) == a).all()
	assert (aurora.curtains(240, 48, night=2, phase=0.2) != a).any()
	assert (aurora.curtains(240, 48, night=1, phase=0.7) != a).any()
	nights = {tuple(aurora.nightPalettes(n)) for n in range(30)}
	assert len(nights) > 5
