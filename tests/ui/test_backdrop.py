"""The dashboard's ground: a flat colour or a gradient, from `background:` or the theme."""
import math

import numpy as np
import pytest
from PySide6.QtGui import QColor
from PySide6.QtCore import QPointF, QRectF, Qt

from LevityDash.lib.ui.colors import backdrop, theme


@pytest.fixture(autouse=True)
def default_theme():
	theme.reset()
	yield
	theme.reset()


def test_no_spec_is_the_theme_background():
	assert backdrop.decode(None).color.name() == '#000000'
	theme.activate('paper')
	assert backdrop.decode(None).color.name() == '#f4efe6'


def test_a_scale_token_is_a_gradient_and_a_colour_token_is_flat():
	theme.activate('dusk')
	ground = backdrop.decode('$sky')
	assert not ground.flat and ground.stops[0][0] == 0 and ground.stops[-1][0] == 1
	assert backdrop.decode('$surface').flat


def test_stops_are_stretched_over_the_board():
	a = backdrop.decode({0: '#000000', 100: '#ffffff'})
	b = backdrop.decode({0: '#000000', 1: '#ffffff'})
	assert [p for p, _ in a.stops] == [p for p, _ in b.stops] == [0, 1]


def test_angle_sets_the_direction():
	rect = QRectF(0, 0, 200, 100)
	down = backdrop.linearGradient(rect, backdrop.decode({'gradient': {0: '#000', 1: '#fff'}}).angle, [(0, QColor(0, 0, 0)), (1, QColor(255, 255, 255))])
	right = backdrop.linearGradient(rect, backdrop.decode({'gradient': {0: '#000', 1: '#fff'}, 'angle': 90}).angle, [(0, QColor(0, 0, 0)), (1, QColor(255, 255, 255))])
	assert down.start().x() == pytest.approx(down.finalStop().x()) and down.start().y() < down.finalStop().y()
	assert right.start().y() == pytest.approx(right.finalStop().y()) and right.start().x() < right.finalStop().x()


def test_a_font_token_is_refused():
	with pytest.raises(theme.ThemeError):
		backdrop.decode('$mono')


SUN = {'by': 'astronomy.sun.elevation', 'top': '$sky-top', 'bottom': '$sky-horizon'}


def test_a_ground_that_follows_a_key_names_it():
	assert backdrop.follows(SUN) == 'astronomy.sun.elevation'
	assert backdrop.follows('$sky') is None and backdrop.follows({'gradient': {0: '#000', 1: '#fff'}}) is None


def test_a_following_ground_is_the_theme_background_until_it_has_a_reading():
	assert backdrop.decode(SUN).flat


def test_a_following_ground_moves_with_the_reading():
	night, dawn, day = (backdrop.decode(SUN, value=v) for v in (-20, 0, 40))
	assert not night.flat and not dawn.flat and not day.flat
	assert night.stops[0][1].lightness() < day.stops[0][1].lightness()
	assert dawn.stops[-1][1].red() > dawn.stops[-1][1].blue()  # a warm horizon at sunrise
	assert day.stops[-1][1].blue() > day.stops[-1][1].red()


def test_a_reading_past_the_ends_is_clamped():
	assert backdrop.decode(SUN, value=-90) == backdrop.decode(SUN, value=-60)
	assert backdrop.decode(SUN, value=90) == backdrop.decode(SUN, value=70)


def test_a_following_ground_needs_both_ends_and_knows_its_keys():
	with pytest.raises(theme.ThemeError, match='bottom'):
		backdrop.decode({'by': 'x', 'top': '$sky-top'}, value=1)
	with pytest.raises(theme.ThemeError, match='unknown keys'):
		backdrop.decode({**SUN, 'colour': 'red'}, value=1)


def test_haze_names_its_key_and_takes_colour_out_of_the_sky():
	spec = {**SUN, 'haze': 'environment.clouds.cover.cover'}
	assert backdrop.hazeKey(spec) == 'environment.clouds.cover.cover' and backdrop.hazeKey(SUN) is None
	clear = backdrop.decode(spec, value=40)
	cloudy = backdrop.decode(spec, value=40, haze=1.0)
	assert backdrop.decode(spec, value=40, haze=0) == clear
	assert cloudy.stops[-1][1].saturationF() < clear.stops[-1][1].saturationF()
	assert cloudy != clear


def test_sky_shorthand_is_the_following_ground():
	assert backdrop.normalize('sky') == backdrop.SKY
	assert backdrop.follows('sky') == 'astronomy.sun.elevation'
	assert backdrop.hazeKey('sky') == 'environment.clouds.cover.cover'
	assert backdrop.decode('sky').flat  # no reading yet
	assert backdrop.decode('sky', value=40) == backdrop.decode(backdrop.SKY, value=40)


def test_sky_shorthand_takes_overrides_and_can_drop_cloud():
	spec = {'sky': True, 'angle': 160, 'haze': False}
	assert backdrop.hazeKey(spec) is None and backdrop.decode(spec, value=0).angle == 160
	assert backdrop.hazeKey({'sky': {'haze': 'x.y'}}) == 'x.y'
	assert backdrop.normalize({'sky': False, 'angle': 90}) == {'angle': 90}


def test_stars_are_an_option_of_the_sky():
	assert backdrop.starLimit('sky') is None
	assert backdrop.starLimit({'sky': True, 'stars': True}) == backdrop.STAR_LIMIT
	assert backdrop.starLimit({'sky': True, 'stars': 4.5}) == 4.5
	assert backdrop.starLimit({'gradient': {0: '#000', 1: '#fff'}, 'stars': True}) is None
	assert backdrop.starOptions({'sky': True, 'stars': True, 'star-time': '2026-12-21T02:00:00Z'}) == {'star-time': '2026-12-21T02:00:00Z'}
	backdrop.decode({'sky': True, 'stars': True}, value=-20)  # known keys


def test_stars_fade_in_with_the_dark_and_out_with_cloud():
	assert backdrop.starAlpha(20) == 0 and backdrop.starAlpha(None) == 0
	assert 0 < backdrop.starAlpha(-6) < 1 and backdrop.starAlpha(-30) == 1
	assert backdrop.starAlpha(-30, 1.0) < backdrop.starAlpha(-30, 0.3) < 1


def test_a_moon_blocks_stars_by_default_and_any_item_can_ask(dashboard):
	from tests.conftest import pump
	from LevityDash.lib.ui.frontends.PySide.Modules import Panel
	scene = dashboard.scene
	slot = Panel(parent=scene.base, geometry={'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'})
	try:
		slot.state = {'items': [
			{'type': 'moon', 'geometry': {'x': '0%', 'y': '0%', 'width': '20%', 'height': '30%'}},
			{'type': 'group', 'occludes-stars': True, 'geometry': {'x': '50%', 'y': '50%', 'width': '20%', 'height': '20%'}, 'items': []},
			{'type': 'group', 'geometry': {'x': '80%', 'y': '80%', 'width': '10%', 'height': '10%'}, 'items': []},
		]}
		pump(dashboard.app, 0.3)
		scene.refreshBackdrop()
		holes = scene._starOcclusion()
		rect = scene.sceneRect()
		assert holes.contains(QPointF(rect.width() * 0.6, rect.height() * 0.6))  # the group that asked
		assert not holes.contains(QPointF(rect.width() * 0.85, rect.height() * 0.85))  # the one that did not
		moon = next(i for i in scene.items() if getattr(i, 'tag', None) == 'moon' or type(i).__name__ == 'Moon')
		assert holes.contains(moon.sceneBoundingRect().center())  # the moon by default
	finally:
		if slot.scene() is not None:
			slot.scene().removeItem(slot)


def test_the_star_layer_builds_at_the_device_density_and_cuts_holes(dashboard):
	from PySide6.QtCore import QRectF
	from PySide6.QtGui import QPainterPath
	from LevityDash.lib.ui.colors.starsky import StarLayer
	spec = {'sky': True, 'stars': True, 'star-time': '2026-12-12T04:00:00Z', 'star-place': [40.7, -74.0]}
	hole = QPainterPath()
	hole.addRect(QRectF(0, 0, 100, 100))
	layer = StarLayer()
	size = QRectF(0, 0, 400, 300)
	whole = layer.pixmap(size, 2.0, spec, -30, 0.0)
	assert whole is not None and whole.width() == 800 and whole.height() == 600 and whole.devicePixelRatio() == 2.0
	cut = layer.pixmap(size, 2.0, spec, -30, 0.0, hole).toImage()
	assert all(cut.pixelColor(x, y).alpha() == 0 for x in range(0, 200, 7) for y in range(0, 200, 7))
	assert backdrop.starOptions({'sky': True, 'stars': True, 'milky-way': False}) == {'milky-way': False}


def test_chromatic_aberration_parts_the_colours_towards_the_edge():
	import numpy as np
	from LevityDash.lib.ui.colors import starsky
	acc = np.zeros((3, 40, 400), dtype=np.float32)
	starsky._fringe(acc, 380.0, 20.0, 1.0, np.array([1.0, 1.0, 1.0], dtype=np.float32), 0.01, (200.0, 20.0))
	xs = [(acc[c] * np.arange(400)[None, :]).sum() / acc[c].sum() for c in range(3)]
	assert xs[0] > xs[1] > xs[2]  # red further out than green, blue further in
	flat = np.zeros_like(acc)
	starsky._fringe(flat, 380.0, 20.0, 1.0, np.array([1.0, 1.0, 1.0], dtype=np.float32), 0.0, (200.0, 20.0))
	assert np.allclose(flat[0], flat[2])


def test_the_milky_way_comes_from_the_photograph_in_galactic_coordinates():
	import numpy as np
	from LevityDash.lib.ui.colors import starsky
	light = starsky._sampleMilkyWay(np.array([5.0, 180.0, 90.0]), np.array([-5.0, 0.0, 45.0])).sum(axis=0)
	assert light[0] > 2 * light[1] > 2 * light[2]  # the Sagittarius star clouds, the anticentre, high above the plane
	clouds = starsky._sampleMilkyWay(np.array([280.5, 302.8]), np.array([-32.9, -44.3])).sum(axis=0)
	assert (clouds > light[2]).all()  # both Magellanic Clouds are there


def test_faint_stars_are_splatted_where_they_are():
	import numpy as np
	from LevityDash.lib.ui.colors import starsky
	acc = np.zeros((3, 20, 30), dtype=np.float32)
	starsky._dust(acc, np.array([5.5, 20.5, -9.0]), np.array([4.5, 12.5, 3.0]), np.ones((3, 3), dtype=np.float32), 0.6)
	assert acc[0, 4, 5] == pytest.approx(1.0) and acc[1, 12, 20] == pytest.approx(1.0)
	assert acc.sum() == pytest.approx(2 * acc[:, :10, :10].sum(), rel=0.01)  # two equal stars; the one off the picture adds nothing


def test_the_illustrated_milky_way_is_procedural_and_dimmer_than_the_photograph():
	import numpy as np
	from LevityDash.lib.ui.colors import starsky
	l, b = np.array([0.0, 0.0, 180.0, 90.0]), np.array([0.0, 40.0, 0.0, 0.0])
	light = starsky._illustratedMilkyWay(l, b).sum(axis=0)
	assert light[0] > 3 * light[2] > 0 and light[0] > 10 * light[1]  # centre brightest, anticentre fainter, none high above the plane
	assert np.allclose(light, starsky._illustratedMilkyWay(l, b).sum(axis=0))  # no randomness between builds
	assert np.allclose(starsky._illustratedMilkyWay(np.array([-180.0]), np.array([2.0])), starsky._illustratedMilkyWay(np.array([180.0]), np.array([2.0])), atol=1e-5)  # it wraps
	assert backdrop.starOptions({'sky': True, 'stars': True, 'milky-way': 'illustrated', 'milky-way-gain': 0.5}) == {'milky-way': 'illustrated', 'milky-way-gain': 0.5}
	photo = starsky._milkyWay((120, 80), 40.0, -75.0, __import__('datetime').datetime(2026, 8, 15, 4, tzinfo=__import__('datetime').timezone.utc), 1.0)
	drawn = starsky._milkyWay((120, 80), 40.0, -75.0, __import__('datetime').datetime(2026, 8, 15, 4, tzinfo=__import__('datetime').timezone.utc), 1.0, 'illustrated')
	mean = lambda image: np.frombuffer(image.constBits(), dtype=np.uint8).reshape(-1, 4)[:, :3].mean()
	assert mean(drawn) < mean(photo)


def test_the_crisp_star_style_is_an_option_and_dims_the_horizon_dust():
	import datetime as dt
	import numpy as np
	from LevityDash.lib.ui.colors import starsky
	assert backdrop.starOptions({'sky': True, 'stars': True, 'star-style': 'crisp'}) == {'star-style': 'crisp'}
	when = dt.datetime(2026, 8, 15, 4, tzinfo=dt.timezone.utc)
	total = lambda image: np.frombuffer(image.constBits(), dtype=np.uint8).astype(np.float64).sum()
	assert 0 < total(starsky._stars((200, 400), 1.0, 40.0, -75.0, when, 4.5, crisp=True)) < total(starsky._stars((200, 400), 1.0, 40.0, -75.0, when, 4.5))
	assert starsky.StarLayer().limit(5.5, -12, 0.0, 0.0) > starsky.StarLayer().limit(5.5, -6, 0.0, 0.0) > starsky.StarLayer().limit(5.5, -1, 0.0, 0.0)  # more stars as it darkens


def test_stars_arrive_one_by_one_as_the_limit_falls():
	import datetime as dt
	import numpy as np
	from LevityDash.lib.ui.colors import starsky
	when = dt.datetime(2026, 8, 15, 4, tzinfo=dt.timezone.utc)
	lit = lambda limit: int((np.frombuffer(starsky._stars((300, 200), 1.0, 40.0, -75.0, when, limit).constBits(), dtype=np.uint8).reshape(-1, 4)[:, 3] > 8).sum())
	counts = [lit(limit) for limit in (1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0)]
	assert counts == sorted(counts) and counts[-1] > counts[0] and len(set(counts)) > 5  # a steady climb, no jumps of a whole batch
	assert starsky.StarLayer().limit(5.5, -8.3, 0.0, 0.0) != starsky.StarLayer().limit(5.5, -8.0, 0.0, 0.0)


def test_the_default_sky_is_crisp_with_no_milky_way(dashboard):
	from PySide6.QtCore import QRectF
	from LevityDash.lib.ui.colors import starsky
	spec = {'sky': True, 'stars': True, 'star-time': '2026-12-12T04:00:00Z', 'star-place': [40.7, -74.0]}
	layer = starsky.StarLayer()
	layer.pixmap(QRectF(0, 0, 200, 150), 1.0, spec, -30, 0.0)
	key, (stars, milky) = layer._built
	assert milky is None
	asked = starsky.StarLayer()
	asked.pixmap(QRectF(0, 0, 200, 150), 1.0, dict(spec, **{'milky-way': True}), -30, 0.0)
	assert asked._built[1][1] is not None


def test_the_moon_and_bright_planets_outlast_the_stars_in_the_morning():
	from LevityDash.lib.ui.colors import starsky
	assert backdrop.skyAlpha(20) > 0.5 and backdrop.skyAlpha(None) == 0
	assert backdrop.twilight(5) == 0  # no stars in daylight, but:
	assert starsky._visible(-4.5, 5) > 0.5 > starsky._visible(0.5, 5) and starsky._visible(-12.0, 30) > 0
	assert starsky._visible(-4.5, -10) == 1.0


def test_sunsets_differ_with_the_weather_and_the_air():
	plain = backdrop.sunsetMood({'high': 0, 'mid': 0, 'low': 0, 'humidity': 50})
	broken = backdrop.sunsetMood({'high': 55, 'mid': 40, 'low': 5, 'humidity': 55})
	grey = backdrop.sunsetMood({'high': 20, 'mid': 60, 'low': 95, 'humidity': 92})
	smoke = backdrop.sunsetMood({'high': 0, 'mid': 0, 'low': 0, 'aqi': 90})
	choked = backdrop.sunsetMood({'high': 0, 'mid': 0, 'low': 0, 'aqi': 190})
	assert backdrop.sunsetMood({}) is None
	assert broken[0] > plain[0] > grey[0] and broken[2] > plain[2]
	assert smoke[1] > plain[1] and smoke[0] > plain[0] > choked[0]
	assert backdrop.sunsetKeys('sky')['low'] == 'environment.clouds.cover.low'


def test_the_mood_moves_the_horizon_colour_only_near_the_horizon_sun():
	spec = {'sky': True, 'stars': True}
	vivid, dull = (0.55, 0.0, 0.0), (1.45, 0.5, 0.8)
	def bottom(mood, sun):
		return backdrop.decode(spec, value=sun, mood=mood).stops[-1][1].name()
	assert bottom(vivid, 0) != bottom(dull, 0)
	assert bottom(vivid, 40) == bottom(dull, 40) and bottom(vivid, -30) == bottom(dull, -30)


def _moonLight(phase=1.0, toward=(1.0, 0.0), north=(0.0, -1.0), alt=math.radians(50), stars=0.0, size=240, radius=100):
	from LevityDash.lib.ui.colors import starsky
	light = np.full((3, size, size), stars, dtype=np.float32)
	cover = np.zeros((1, size, size), dtype=np.float32)
	starsky._moon(light, cover, size / 2, size / 2, radius, phase, toward, 1.0, north, (0.0, 0.0), alt)
	return starsky._tone(light)


def test_the_moon_is_a_textured_near_white_face_with_soft_grey_maria():
	from LevityDash.lib.ui.colors import starsky
	assert starsky._moonTexture() is not None
	light = _moonLight()
	face = light[:, 40:200, 40:200].mean(axis=0)
	assert 0.6 < face.mean() < 0.95  # bright, not blown out
	assert 0.05 < np.percentile(face, 95) - np.percentile(face, 5) < 0.35  # maria show, softly
	r, g, b = (light[c, 120, 120] for c in range(3))
	assert r >= g >= b and r - b < 0.12  # a hint of warmth, not yellow


def test_the_moon_is_turned_so_its_north_is_where_the_sky_says():
	# the northern maria (Imbrium, Serenitatis) are darker than the southern highlands (Tycho): north up, the top is darker
	up = _moonLight(north=(0.0, -1.0)).mean(axis=0)
	down = _moonLight(north=(0.0, 1.0)).mean(axis=0)
	assert up[60:110, 60:180].mean() < up[130:180, 60:180].mean()
	assert down[60:110, 60:180].mean() > down[130:180, 60:180].mean()


def test_the_moon_hides_the_stars_behind_it_and_earthshine_only_lights_a_crescent():
	from LevityDash.lib.ui.colors import starsky
	crescent = _moonLight(phase=0.08, stars=0.5)
	half = _moonLight(phase=0.5, stars=0.5)
	sky = float(starsky._tone(np.full((3, 1, 1), 0.5, dtype=np.float32))[0, 0, 0])
	dark = (60, 120)  # on the disc, on the side away from the sun (the sun is to the right)
	assert crescent[:, dark[1], dark[0]].max() < sky * 0.5  # the stars are gone behind it
	# earthshine is the blue of the earth, not just a brightening: only the crescent's dark side has it
	crescentBlue = float(crescent[2, dark[1], dark[0]] - crescent[0, dark[1], dark[0]])
	halfBlue = float(half[2, dark[1], dark[0]] - half[0, dark[1], dark[0]])
	assert crescentBlue > 0.005 > halfBlue
	assert half[:, 5, 5].max() == pytest.approx(sky, abs=0.02)  # off the disc nothing changes


def test_the_sky_faces_south_unless_a_direction_is_set():
	from LevityDash.lib.ui.colors import starsky
	assert starsky._view({'stars': True}) == (180.0, 120.0)


def test_star_view_still_names_the_direction():
	from LevityDash.lib.ui.colors import starsky
	assert starsky._view({'star-view': 'north'}) == (0.0, 120.0)
	assert starsky._view({'star-view': 'E', 'star-fov': 90}) == (90.0, 90.0)
	assert starsky._view({'star-view': 250}) == (250.0, 120.0)
	assert starsky._view({'star-view': 'all-sky'}) is None
	assert starsky._view({'star-view': None}) is None


def test_a_facing_turns_the_sky_and_star_view_still_wins():
	from LevityDash.lib.ui.colors import starsky
	assert starsky._view({'stars': True, 'facing': 'W'}) == (270.0, 120.0)
	assert starsky._view({'stars': True, 'facing': 'N', 'star-view': 'E'}) == (90.0, 120.0)
	assert backdrop.starOptions({'sky': True, 'stars': True, 'facing': 'NNE'}) == {'facing': 'NNE'}


def test_the_sky_takes_its_section_then_the_global(monkeypatch):
	from LevityDash.lib import facing
	from LevityDash.lib.ui.colors import starsky
	monkeypatch.setattr(facing, 'configuredFacing', lambda config=None: 'SSW')
	assert starsky._view({'stars': True}) == (202.5, 120.0)
	monkeypatch.setattr(facing, 'skyFacing', lambda config=None: 'ENE')
	assert starsky._view({'stars': True}) == (67.5, 120.0)
	monkeypatch.setattr(facing, 'skyFacing', lambda config=None: 'nowhere')
	monkeypatch.setattr(facing, 'configuredFacing', lambda config=None: None)
	assert starsky._view({'stars': True}) == (180.0, 120.0)  # unreadable: reported, and the sky faces south
