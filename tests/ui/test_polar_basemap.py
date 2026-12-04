"""The aircraft radar's basemap: projection, level of detail, the cache, and that it never blocks or fails a paint.

The geometry here is synthetic on purpose: no test carries the maintainer's location, and none needs the network.
"""
import json

import pytest

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import basemap


# -- projection -----------------------------------------------------------------------------------------------------


def test_the_centre_is_the_middle_and_a_rim_point_is_the_rim():
	center = (0.0, 0.0)
	assert basemap.plotPoint(0.0, 0.0, center, 50.0, 100.0, 100.0, 100.0) == (100.0, 100.0)
	north = basemap.plotPoint(50.0/60.0, 0.0, center, 50.0, 100.0, 100.0, 100.0)
	east = basemap.plotPoint(0.0, 50.0/60.0, center, 50.0, 100.0, 100.0, 100.0)
	assert north == pytest.approx((100.0, 0.0), abs=0.2)
	assert east == pytest.approx((200.0, 100.0), abs=0.2)


def test_a_bearing_is_clockwise_from_north_and_a_distance_is_nautical_miles():
	assert basemap.bearingDistance(0.0, 10.0) == pytest.approx((0.0, 10.0))
	assert basemap.bearingDistance(10.0, 0.0) == pytest.approx((90.0, 10.0))
	assert basemap.bearingDistance(0.0, -10.0) == pytest.approx((180.0, 10.0))
	bearing, distance = basemap.offsetMiles(1.0, 0.0, (0.0, 0.0))
	assert bearing == pytest.approx(0.0) and distance == pytest.approx(60.0, abs=0.1)


def test_a_circle_is_a_box_of_the_right_span():
	south, west, north, east = basemap.bbox((0.0, 0.0), 60.0)
	assert (north - south)/2.0 == pytest.approx(1.0, abs=0.1)
	assert (east - west)/2.0 == pytest.approx(1.0, abs=0.1)


# -- level of detail ------------------------------------------------------------------------------------------------


def test_a_land_ring_that_encloses_the_view_is_kept_even_with_no_vertex_inside():
	continent = basemap.Line('land', ((-3.0, -3.0), (3.0, -3.0), (3.0, 3.0), (-3.0, 3.0)), True)
	assert basemap._nearby([continent], basemap.bbox((0.0, 0.0), 20.0)) == [continent]


def test_roads_thin_out_as_the_range_opens_and_are_gone_beyond_it():
	near = basemap.roadClasses(8)
	medium = basemap.roadClasses(25)
	far = basemap.roadClasses(80)
	assert 'secondary' in near and 'secondary' not in medium
	assert 'primary' in medium and 'primary' not in far
	assert far == ('motorway',)
	assert basemap.roadClasses(300) == ()
	assert basemap.roadClasses(0) == ()


def test_a_road_cache_key_quantises_the_centre_and_buckets_the_range():
	first = basemap.roadsCacheKey((1.234, 2.345), 8.0)
	assert first == basemap.roadsCacheKey((1.2344, 2.3451), 8.0)
	assert first != basemap.roadsCacheKey((1.3, -2.3), 8.0)
	assert basemap.roadsCacheKey((0.0, 0.0), 8.0).split('_')[2] == '10'
	assert basemap.roadsCacheKey((0.0, 0.0), 55.0).split('_')[2] == '100'


# -- the cache and the offline path ----------------------------------------------------------------------------------


def _geojson(geometry: str, coordinates):
	return json.dumps({'type': 'FeatureCollection', 'features': [{'type': 'Feature', 'geometry': {'type': geometry, 'coordinates': coordinates}}]}).encode()


LAND = _geojson('Polygon', [[[-0.2, -0.2], [0.2, -0.2], [0.2, 0.2], [-0.2, 0.2], [-0.2, -0.2]]])
COAST = _geojson('LineString', [[-0.2, 0.2], [0.2, 0.2]])
BORDER = _geojson('LineString', [[-0.2, 0.0], [0.2, 0.0]])
STATES = _geojson('MultiLineString', [[[-0.2, -0.1], [0.2, -0.1]]])
ROADS = json.dumps({'elements': [
	{'type': 'way', 'tags': {'highway': 'motorway'}, 'geometry': [{'lat': 0.0, 'lon': -0.1}, {'lat': 0.0, 'lon': 0.1}]},
	{'type': 'way', 'tags': {'highway': 'secondary'}, 'geometry': [{'lat': -0.1, 'lon': 0.0}, {'lat': 0.1, 'lon': 0.0}]},
]}).encode()


def _fetcher(calls):
	answers = {
		'ne_10m_land.geojson': LAND, 'ne_10m_coastline.geojson': COAST,
		'ne_10m_admin_0_boundary_lines_land.geojson': BORDER, 'ne_10m_admin_1_states_provinces_lines.geojson': STATES,
	}

	def fetch(url, data=None):
		calls.append(url)
		for name, body in answers.items():
			if url.endswith(name):
				return body
		return ROADS
	return fetch


def test_outline_is_downloaded_once_then_read_from_disk(tmp_path):
	basemap.clearMemoryCache()
	calls = []
	fetch = _fetcher(calls)
	first = basemap.load((0.0, 0.0), 20.0, 'outline', directory=tmp_path, fetcher=fetch)
	assert not first.isEmpty
	assert {line.kind for line in first.lines} == {'land', 'coast', 'border', 'state'}
	assert len(calls) == 4
	basemap.clearMemoryCache()  # a restart: only the disk cache is left
	before = len(calls)
	second = basemap.load((0.0, 0.0), 20.0, 'outline', directory=tmp_path, fetcher=fetch)
	assert len(calls) == before
	assert len(second.lines) == len(first.lines)
	assert second.attribution == ''  # Natural Earth is public domain: nothing has to be printed on screen


def test_roads_are_parsed_by_class_and_cached_for_the_week(tmp_path):
	basemap.clearMemoryCache()
	calls = []
	fetch = _fetcher(calls)
	data = basemap.load((0.0, 0.0), 10.0, 'roads', directory=tmp_path, fetcher=fetch)
	roads = [line for line in data.lines if line.kind == 'road']
	assert {line.rank for line in roads} == {0, 3}
	assert 'OpenStreetMap' in data.attribution
	basemap.clearMemoryCache()
	before = len(calls)
	basemap.load((0.0, 0.0), 10.0, 'roads', directory=tmp_path, fetcher=fetch)
	assert len(calls) == before


def test_an_overpass_error_is_not_cached_as_an_empty_map(tmp_path):
	basemap.clearMemoryCache()
	real = _fetcher([])

	def fetch(url, data=None):
		if 'overpass' in url:
			return json.dumps({'remark': 'runtime error: the queue is full'}).encode()
		return real(url, data)

	data = basemap.load((0.0, 0.0), 10.0, 'roads', directory=tmp_path, fetcher=fetch)
	assert [line for line in data.lines if line.kind == 'road'] == []
	assert not list((tmp_path/'roads').glob('*.json')), 'a failed query is a miss, not an empty map kept for a week'


def test_an_offline_start_is_an_empty_map_not_an_error(tmp_path):
	def offline(url, data=None):
		raise OSError('no network')
	empty = basemap.load((0.0, 0.0), 20.0, 'roads', directory=tmp_path, fetcher=offline)
	assert empty.isEmpty and empty.attribution == ''
	assert basemap.load(None, 20.0, 'outline', directory=tmp_path, fetcher=offline).isEmpty
	assert basemap.load((0.0, 0.0), 20.0, 'off', directory=tmp_path, fetcher=offline).isEmpty


def test_a_stale_cache_still_answers_when_the_fetch_fails(tmp_path):
	basemap.clearMemoryCache()
	calls = []
	fetch = _fetcher(calls)
	basemap.load((0.0, 0.0), 20.0, 'outline', directory=tmp_path, fetcher=fetch)
	basemap.clearMemoryCache()

	def offline(url, data=None):
		raise OSError('no network')
	# A year later every file is stale: the cache is read rather than the radar going bare.
	from pathlib import Path
	for path in Path(tmp_path/'natural-earth').glob('*.json'):
		path.touch()
	data = basemap.load((0.0, 0.0), 20.0, 'outline', directory=tmp_path, fetcher=offline, now=__import__('time').time() + 400*86400)
	assert not data.isEmpty


def test_the_cache_directory_can_be_moved_out_of_the_tree(tmp_path, monkeypatch):
	monkeypatch.setenv('LEVITY_BASEMAP_CACHE', str(tmp_path/'elsewhere'))
	assert basemap.cacheDirectory() == tmp_path/'elsewhere'


# -- painting -------------------------------------------------------------------------------------------------------


def _painted(data=None, radius=100.0):
	from PySide6.QtGui import QColor
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import basemap_paint, draw

	look = draw.Look(*(QColor('#ffffff') for _ in range(5)))
	style = basemap_paint.styleFor(look)
	if data is None:
		data = basemap.Basemap((
			basemap.Line('land', ((-0.2, -0.2), (0.2, -0.2), (0.2, 0.2), (-0.2, 0.2)), True),
			basemap.Line('coast', ((-0.2, 0.2), (0.2, 0.2))),
			basemap.Line('border', ((-0.2, 0.0), (0.2, 0.0))),
			basemap.Line('road', ((-0.1, 0.0), (0.1, 0.0)), False, 0),
		))
	return basemap_paint.render(radius, data, (0.0, 0.0), 20.0, style)


def test_the_basemap_paints_inside_its_disc_and_leaves_the_corners_clear():
	image = _painted()
	assert image.width() == image.height() == 200
	centre = image.pixelColor(100, 100)
	assert centre.alpha() > 0
	assert image.pixelColor(0, 0).alpha() == 0
	assert image.pixelColor(199, 199).alpha() == 0


def test_an_empty_basemap_is_a_transparent_image():
	image = _painted(basemap.Basemap())
	assert all(image.pixelColor(x, 50).alpha() == 0 for x in (0, 100, 199))


def test_the_radar_paints_without_a_basemap_and_turns_one_with_facing():
	from PySide6.QtCore import QRectF
	from PySide6.QtGui import QColor, QImage, QPainter
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import draw, radar

	look = draw.Look(*(QColor('#ffffff') for _ in range(5)))

	def grab(facing, mapImage=None):
		image = QImage(400, 400, QImage.Format.Format_ARGB32)
		image.fill(QColor('black'))
		painter = QPainter(image)
		radar.drawRadar(
			painter, look, QRectF(0, 0, 400, 400), [], 50.0, 0, 0, lambda _: QColor('#ff00ff'), 0, False,
			glyphs=False, legend=False, facing=facing, basemap=mapImage,
		)
		painter.end()
		return image

	bare = grab(0.0)
	assert bare.pixelColor(200, 200) != QColor('black')  # the centre dot is still drawn

	mark = QImage(400, 400, QImage.Format.Format_ARGB32_Premultiplied)
	mark.fill(QColor(0, 0, 0, 0))
	painter = QPainter(mark)
	painter.fillRect(190, 40, 20, 40, QColor('#ff0000'))
	painter.end()
	up, down = grab(0.0, mark), grab(180.0, mark)
	assert up.pixelColor(200, 80).red() > 200
	assert down.pixelColor(200, 80).red() < 100
	assert down.pixelColor(200, 320).red() > 200
