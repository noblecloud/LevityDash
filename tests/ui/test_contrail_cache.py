"""Contrails seen from far away, drifting rigidly, drawn once (`canvas/skysource.py` `ctWidth`, `_trailGroups`; `canvas/skydriver.py` bodies)."""
import time

import pytest

from LevityDash.lib.airframes import spreadFrom
from LevityDash.lib.ui.frontends.PySide.canvas import skysource
from LevityDash.lib.ui.frontends.PySide.canvas.skysource import CONTRAIL_DIST, SkySource, TrailGroup, ctWidth

PATH = ';'.join(f'{age}:90:{round(2 + age / 15, 2)}' for age in (300, 240, 180, 120, 90, 60, 30, 0))


def _source(humidity=0.6):
	source = SkySource(None)
	source.air = None
	source.o['contrails'] = True
	source.o['contrail-humidity'] = humidity
	source.planes = [{'path': PATH, 'type': 'A320', 'category': '', 'altitude': 36000, 'heading': 90, 'speed': 450, 'seen': time.monotonic(), 'slot': 3}]
	return source


def test_a_trail_is_drawn_as_far_away():
	km = skysource.DEFAULTS['clouds-span'] / 800 / CONTRAIL_DIST  # a pixel of the window, in trail kilometres
	assert 2 * ctWidth(0.0) / km < 2.0, 'a fresh trail is a pixel or two wide'
	assert 2 * ctWidth(60.0) / km < 6.0, 'a minute on, a few pixels'
	assert ctWidth(300.0) / km < 8.0


def test_only_ice_supersaturated_air_spreads():
	assert ctWidth(900.0, 1.0) < 0.35 and ctWidth(900.0, 0.7) < 0.35, 'dry air: thin however long it lasts'
	assert ctWidth(900.0, 3.0) > 3 * ctWidth(900.0, 1.0), 'supersaturated: a band'
	assert spreadFrom(0.6) == 1.0 and spreadFrom(0.8) == 1.0
	assert spreadFrom(1.0) == pytest.approx(3.0) and spreadFrom(0.9) > 1.1


def test_births_do_not_move_as_the_trail_ages(monkeypatch):
	"""The noise runs on the moment a bit of air was laid down, so the pattern is a rigid shape: waiting does not change any birth."""
	source = _source(0.9)  # (a life long enough that no segment is clipped to it)
	first = list(source._trailGroups(1280, 800))
	assert len(first) == 1 and first[0].key == 3 and len(first[0].segments) >= 3
	real = time.monotonic
	monkeypatch.setattr(time, 'monotonic', lambda: real() + 40.0)  # 40 seconds later, the same report
	later = list(source._trailGroups(1280, 800))[0]
	for b in later.births[:-1]:  # (the oldest segments may have run out of life meanwhile, and the plane has flown on: a new head)
		assert any(abs(a - b) < 0.5 for a in first[0].births), b
	# What the shader is told about the clock (`data4.w`) minus a segment's age is that birth.
	d1, d4 = later.segments[0][0], later.segments[0][3]
	ageB = int(d1[2]) % 4096
	assert d4[3] - ageB == pytest.approx(later.births[0], abs=1.0)
	assert later.drift[0] != 0.0 or later.drift[1] != 0.0


def test_a_group_finds_where_a_body_ended():
	group = TrailGroup(1, (0.0, 0.0), [None] * 4, [10.0, 20.0, 31.0, 40.0])
	assert group.indexOf(31.4) == 2 and group.indexOf(25.0) is None


@pytest.fixture
def driver(monkeypatch):
	from PySide6.QtGui import QBrush, QColor, QImage
	from PySide6.QtWidgets import QApplication, QGraphicsScene, QGraphicsView
	from LevityDash.lib.ui.frontends.PySide.canvas.skydriver import CloudSkyDriver

	class Scene(QGraphicsScene):
		skyLayer = None
		skyOff = False

		def backdrop(self):
			return QBrush(QColor(20, 60, 160))

	scene = Scene(0, 0, 1280, 800)
	view = QGraphicsView(scene)
	view.resize(1280, 800)
	view.show()
	QApplication.processEvents()
	sky = CloudSkyDriver(view)
	sky._begun.stop()
	sky._ready, sky._picture = True, QImage(4, 4, QImage.Format.Format_RGBA8888_Premultiplied)
	sky.o['contrails'] = True
	sky.o['contrail-humidity'] = 0.6
	sky.air = None
	sky.planes = _source().planes

	class Engine:
		trailsBusy = False

		def __init__(self):
			self.requests = []

		def requestTrails(self, window, scale, segments, box, session=None):
			self.requests.append((list(segments), box, scale))
			self.trailsBusy = True
			return True

	engine = Engine()
	monkeypatch.setattr(sky, '_engine', lambda: engine)
	yield sky, engine
	sky._inputsTimer.stop()
	sky._trailTimer.stop()
	view.close()


def _answer(sky, engine):
	"""The engine's picture for the last request, as the thread would hand it back."""
	from PySide6.QtGui import QImage
	segments, box, scale = engine.requests[-1]
	image = QImage(max(1, round(box[2] * scale)), max(1, round(box[3] * scale)), QImage.Format.Format_RGBA8888_Premultiplied)
	image.fill(0)
	engine.trailsBusy = False
	sky._trailsDone(image, {'render': 2.0, 'readback': 0.5, 'origin': (box[0], box[1])})


def _settle(sky, engine):
	"""A new trail's three pictures: the whole trail (it shows at once), its body, then the head cut against the body."""
	for _ in range(3):
		sky._makeTrails()
		_answer(sky, engine)


def test_the_body_is_drawn_once_then_only_the_head(driver):
	sky, engine = driver
	sky._makeTrails()
	whole, _, _ = engine.requests[-1]
	assert sky.trailReport(False)['bodies'] == 0
	_answer(sky, engine)
	assert sky.trailReport(False)['heads'] == 1 and sky._trailPixmap is not None and not sky._bodies, 'a new trail is on screen after its first picture'
	sky._makeTrails()
	body, _, _ = engine.requests[-1]
	_answer(sky, engine)
	assert sky.trailReport(False)['bodies'] == 1 and 3 in sky._newBodies and not sky._bodies, 'held until the head cut against it arrives'
	sky._makeTrails()
	head, _, _ = engine.requests[-1]
	assert 0 < len(head) < len(whole) and len(body) + len(head) <= len(whole) + 1, 'the head is the newest segment(s) only'
	_answer(sky, engine)
	assert 3 in sky._bodies and not sky._newBodies and sky._trailPixmap is not None
	assert sky.trailReport(False)['heads'] == 2
	# Ticks go on: head pictures only, the body stays as it was drawn.
	for _ in range(5):
		sky._makeTrails()
		assert len(engine.requests[-1][0]) == len(head)
		_answer(sky, engine)
	report = sky.trailReport()
	assert report['bodies'] == 1 and report['heads'] == 7


def test_the_body_slides_with_the_air_and_is_drawn_again_after_a_while(driver):
	from LevityDash.lib.ui.frontends.PySide.canvas import skydriver
	sky, engine = driver
	sky.o['contrail-drift'] = 3.0  # a stiff wind, so that a short wait moves it
	_settle(sky, engine)
	body = sky._bodies[3]
	assert body.offset == (0, 0)
	vx, vy = body.drift
	sky._slideBodies(body.t0 + 30.0)
	assert body.offset == (round(vx * 30.0), round(vy * 30.0)) and body.offset != (0, 0) or abs(vx) + abs(vy) < 0.05
	# Not yet due: a head picture. Due after BODY_REFRESH seconds: the body again.
	sky._makeTrails()
	assert len(engine.requests[-1][0]) < len(sky._bodies[3].parts) + 99
	_answer(sky, engine)
	body.t0 -= skydriver.BODY_REFRESH + 1.0
	count = len(engine.requests[-1][0])
	sky._makeTrails()
	assert len(engine.requests[-1][0]) > count, 'the whole body, drawn again'
	_answer(sky, engine)
	assert sky._newBodies[3] is not body
	sky._makeTrails(); _answer(sky, engine)
	assert sky._bodies[3] is not body, 'swapped in with the head picture cut against it'


def test_a_trail_whose_aircraft_left_stays_in_the_sky_until_its_life_is_over(driver, monkeypatch):
	sky, engine = driver
	_settle(sky, engine)
	assert sky._bodies
	sky.planes = []  # gone from the feed
	sky._makeTrails()
	assert sky._bodies and sky._trailPixmap is not None, 'the trail is still there'
	real = time.monotonic
	monkeypatch.setattr(time, 'monotonic', lambda: real() + 3000.0)  # long past its life
	sky._makeTrails()
	assert not sky._bodies and sky._trailPixmap is None


def test_a_body_keeps_only_the_squares_under_the_trail(driver):
	"""The engine's picture covers the trail's bounding box; a long diagonal makes that most of the window and mostly empty."""
	from PySide6.QtCore import QRectF
	from PySide6.QtGui import QImage
	from LevityDash.lib.ui.frontends.PySide.canvas.skydriver import _Body
	sky, engine = driver
	box, scale = QRectF(0, 0, 960, 960), 2.0
	image = QImage(1920, 1920, QImage.Format.Format_RGBA8888_Premultiplied)
	image.fill(0)
	cells = set()
	sky._cells((0, 0), (960, 960), 4.0, cells)
	body = _Body(image, box, scale, cells, sky._runs(cells), box, 0.0, (0.0, 0.0), 1.0)
	assert 0 < body.bytes < 0.4 * image.sizeInBytes(), 'a diagonal costs a fraction of its bounding box'
	assert body.bytes == sum(p.width() * p.height() * 4 for p, _ in body.parts)
	# Rows are cut on the cell grid at whole pixels, so neighbouring rows meet exactly: nothing blended twice, nothing bare between them.
	assert all(round(r.top() * scale) % round(sky.CELL * scale) == 0 for _, r in body.parts)
	assert all(abs(r.top() * scale - round(r.top() * scale)) < 1e-6 and abs(r.bottom() * scale - round(r.bottom() * scale)) < 1e-6 for _, r in body.parts)


def test_bodies_stay_under_the_cap_and_the_least_recently_drawn_goes(driver):
	from LevityDash.lib.ui.frontends.PySide.canvas import skydriver
	sky, engine = driver
	_settle(sky, engine)
	first = sky._bodies[3]
	assert first.bytes > 0 and sky.bodyBytes() == first.bytes
	# A second aircraft's body, drawn more recently, and a cap that holds only one of them.
	second = skydriver._Body.__new__(skydriver._Body)
	for name in skydriver._Body.__slots__:
		setattr(second, name, getattr(first, name))
	second.used = first.used + 10.0
	sky._bodies[4] = second
	sky.o['contrail-body-mb'] = first.bytes * 1.5 / 1048576
	sky._trimBodies()
	assert 3 not in sky._bodies and 4 in sky._bodies, 'the one drawn longest ago goes'
	assert first in sky._retired, 'it stays on screen until the head picture that draws its trail whole lands'
	assert sky._noBody[3] > time.monotonic(), 'and it is not made again at once'
	sky.o['contrail-body-mb'] = 0.0
	sky._trimBodies()
	assert not sky._bodies


def test_a_body_bigger_than_the_cap_is_not_kept(driver):
	sky, engine = driver
	sky.o['contrail-body-mb'] = 0.0
	_settle(sky, engine)
	assert not sky._bodies and not sky._newBodies and sky.bodyBytes() == 0
	assert 3 in sky._noBody


def _two(source, key, now):
	row = {'path': PATH, 'type': 'A320', 'category': '', 'altitude': 36000, 'heading': 90, 'speed': 450, 'seen': now, 'slot': 0, 'key': key}
	return row


def test_trails_differ_from_each_other_and_stay_the_same_per_aircraft():
	source = _source(0.9)
	now = time.monotonic()
	source.planes = [_two(source, k, now) for k in ('AAL1', 'DAL22', 'UAL333', 'SWA4')]
	first = {g.key: g for g in source._trailGroups(1280, 800)}
	sizes = {g.segments[0][0][3] for g in first.values()}
	widths = {round(g.segments[-1][4], 1) for g in first.values()}
	assert len(first) == 4 and len(sizes) > 1, 'each aircraft draws its trail at its own size (the span in its view code)'
	assert len(widths) > 1
	again = {g.key: g for g in source._trailGroups(1280, 800)}
	assert {k: g.segments[0][0][3] for k, g in again.items()} == {k: g.segments[0][0][3] for k, g in first.items()}


def test_no_variety_means_one_size():
	source = _source(0.9)
	source.o['contrail-variety'] = 0.0
	now = time.monotonic()
	source.planes = [_two(source, k, now) for k in ('AAL1', 'DAL22')]
	assert len({g.segments[0][0][3] for g in source._trailGroups(1280, 800)}) == 1


def test_the_head_does_not_hop_when_a_new_fix_lands(monkeypatch):
	source = _source(0.9)
	source.o['contrail-variety'] = 0.0
	real = time.monotonic()
	clock = [real]
	monkeypatch.setattr(time, 'monotonic', lambda: clock[0])
	now = clock[0]
	row = _two(source, 'AAL1', now)
	source.planes = [row]
	head = lambda: list(source._trailGroups(1280, 800))[0].segments[-1][6]
	before = head()
	clock[0] += 30.0  # a new poll: the aircraft is 3 px further along than the guess said
	row = dict(row, path=PATH.replace('0:90:' + str(round(2 + 0 / 15, 2)), '0:90:' + str(round(2 + 0 / 15, 2))) + ';0:90:2.9', seen=clock[0])
	source.planes = [row]
	after = head()
	assert abs(after[0] - before[0]) < 40 and abs(after[1] - before[1]) < 40
