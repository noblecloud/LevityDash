"""Contrails that do not blink and do not stop on an edge (`canvas/skysource.py` `TrailTrack`, `_trailGroups`; `canvas/skydriver.py`; `devtools/sky_clouds/trail_blink.py`)."""
import importlib.util
import math
import random
import time
from pathlib import Path

import pytest

from LevityDash.lib.plugins.builtin.Aircraft import encodePath
from LevityDash.lib.ui.frontends.PySide.canvas import skysource
from LevityDash.lib.ui.frontends.PySide.canvas.skysource import SkySource

_SIM = Path(skysource.__file__).parents[6] / 'LevityDash' / 'devtools' / 'sky_clouds' / 'trail_blink.py'


def _sim():
	spec = importlib.util.spec_from_file_location('trail_blink_sim', _SIM)
	module = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(module)
	return module


@pytest.fixture
def clock(monkeypatch):
	"""`time.monotonic` under test control (the module-level `time` of `skysource` is the real module)."""
	state = {'t': 5000.0}
	monkeypatch.setattr(time, 'monotonic', lambda: state['t'])
	return state


def _row(path, seen, callsign='ABC1', slot=1, **extra):
	return {'path': path, 'type': 'A320', 'category': '', 'altitude': 36000, 'heading': 90, 'speed': 450, 'seen': seen, 'slot': slot,
	        'key': callsign or slot, 'callsign': callsign, **extra}


def _source(humidity=0.9):
	source = SkySource(None)
	source.air = None
	source.o['contrails'] = True
	source.o['contrail-humidity'] = humidity
	source.o['contrail-drift'] = 0.0
	return source


def _fixes(now, seconds, every=1.0):
	"""East-bound fixes `(when, bearing, distance)` for the last `seconds`, one a second: a plane flying 450 knots along the line 90 degrees from you."""
	out, t = [], now - seconds
	while t <= now:
		x = -8.0 + 0.125 * (t - (now - seconds))  # nautical miles east of you
		out.append((t, 90.0 if x > 0 else 270.0, abs(x)))
		t += every
	return out


def test_a_trail_keeps_its_births_through_every_poll(clock):
	"""The same bits of air have the same birth at each poll, though the display hears of each path up to five seconds late and the plugin rounds
	ages to seconds and decimates to a new phase: a cached body was never found again (it was dropped and drawn again, and was gone meanwhile)."""
	rng = random.Random(4)
	source = _source()
	known = []
	for poll in range(60):
		clock['t'] += 5.0
		now = clock['t']
		latency = rng.uniform(0.0, 5.0)  # the display notices this version this late
		fixes = _fixes(now - latency, min(1200.0, 100.0 + poll * 5.0), every=1.0)
		source.planes = [_row(encodePath(fixes, now - latency), now)]
		groups = list(source._trailGroups(1280, 800))
		assert len(groups) == 1
		if poll > 8:
			assert groups[0].cut is not None, 'a trail with a few segments has a body'
			assert groups[0].indexOf(groups[0].cut, 1e-3) is not None, f'poll {poll}: the cut of the body is still the start of a segment'
			for birth in groups[0].births[:-3]:  # (the newest end follows the aircraft; everything older is a point that was remembered)
				assert any(abs(birth - k) < 0.01 for k in known), f'poll {poll}: a bit of trail with a birth it did not have before'
		known.extend(groups[0].births)


def test_a_trail_is_the_aircrafts_not_the_slots(clock):
	"""Planes are ranked into slots by distance; the trail follows the callsign when another plane passes and takes its slot."""
	source = _source()
	now = clock['t']
	fixes = _fixes(now, 200.0)
	source.planes = [_row(encodePath(fixes, now), now, 'AAA1', slot=1)]
	first = list(source._trailGroups(1280, 800))
	clock['t'] += 5.0
	later = clock['t']
	fixes = fixes + [(later, 90.0, fixes[-1][2] + 0.6)]
	source.planes = [_row(encodePath(_fixes(later, 100.0), later), later, 'BBB2', slot=1), _row(encodePath(fixes, later), later, 'AAA1', slot=2)]
	second = {g.key: g for g in source._trailGroups(1280, 800)}
	assert set(second) == {'AAA1', 'BBB2'} and first[0].key == 'AAA1'
	assert second['AAA1'].births[0] == pytest.approx(first[0].births[0], abs=1e-6), 'the same trail, whatever slot it is in'


def test_a_poll_without_the_path_does_not_end_the_trail(clock):
	source = _source()
	now = clock['t']
	source.planes = [_row(encodePath(_fixes(now, 300.0), now), now)]
	assert list(source._trailGroups(1280, 800))
	clock['t'] += 5.0
	source.planes = []  # the plugin answered a poll with nothing in the slot
	groups = list(source._trailGroups(1280, 800))
	assert groups and groups[0].live, 'still drawn, and still being laid (a plane is given 20 s before it counts as gone)'
	clock['t'] += 30.0
	groups = list(source._trailGroups(1280, 800))
	assert groups and not groups[0].live, 'gone: it fades at its newer end'
	clock['t'] += 3000.0
	assert not list(source._trailGroups(1280, 800)) and not source._tracks, 'past its life it is forgotten'


def _fadeOf(segment):
	"""(share of opacity the segment's newer end gives up, the older end's) as `clouds.frag` reads `data3.w`."""
	soft = math.floor(segment[2][3] / 16.0)
	a = soft // 101
	return a / 100.0, (soft - a * 101) / 100.0


def test_the_oldest_end_of_a_trail_fades_instead_of_stopping(clock):
	"""A path is kept for 20 minutes (and a trail begins where the aircraft was first seen): a trail with life left there ends soft."""
	source = _source()
	now = clock['t']
	source.planes = [_row(encodePath(_fixes(now, 300.0, every=5.0), now), now)]
	group = list(source._trailGroups(1280, 800))[0]
	first, last = group.segments[0], group.segments[-1]
	assert _fadeOf(first)[1] == 1.0, 'nothing is left at the very oldest end'
	assert _fadeOf(last)[0] == 0.0, 'the aircraft end is not faded'
	# monotone: the further from the oldest end, the more opacity is left
	older = [_fadeOf(s)[1] for s in group.segments]
	assert older == sorted(older, reverse=True)
	assert any(0.0 < _fadeOf(s)[1] < 1.0 for s in group.segments) or len(group.segments) < 3


def test_a_trail_that_runs_out_of_life_first_is_not_faded_twice(clock):
	source = _source(0.6)  # life ~260 s
	source.o['contrail-variety'] = 0.0  # (kinds of trail change the life)
	now = clock['t']
	source.planes = [_row(encodePath(_fixes(now, 600.0, every=5.0), now), now)]
	group = list(source._trailGroups(1280, 800))[0]
	assert all(_fadeOf(s)[1] == 0.0 for s in group.segments[:1]), 'the life fade ends it, the path end does not matter'


def test_a_gone_aircrafts_trail_fades_at_its_newer_end_too(clock):
	source = _source()
	now = clock['t']
	source.planes = [_row(encodePath(_fixes(now, 300.0, every=5.0), now), now)]
	list(source._trailGroups(1280, 800))
	clock['t'] += 40.0
	source.planes = []
	group = list(source._trailGroups(1280, 800))[0]
	assert not group.live
	assert _fadeOf(group.segments[-1])[0] == 1.0, 'the newest end is a soft one'


def test_the_cells_of_a_stroke_cover_all_of_it():
	"""A stroke clipping a corner of a grid square between two samples half a square apart was left out: that bit of trail was not painted, and the gap came
	and went as the trail slid across the grid."""
	from LevityDash.lib.ui.frontends.PySide.canvas.skydriver import CloudSkyDriver
	rng = random.Random(3)

	class Holder:
		CELL = CloudSkyDriver.CELL
		_cells = CloudSkyDriver._cells

	holder = Holder()
	for _ in range(300):
		a = (rng.uniform(100, 1100), rng.uniform(100, 700))
		angle = rng.uniform(0, 2 * math.pi)
		length = rng.uniform(15, 400)
		b = (a[0] + length * math.cos(angle), a[1] + length * math.sin(angle))
		lineWidth = rng.choice([6, 8, 12, 20])
		cells = set()
		holder._cells(a, b, lineWidth, cells)
		for i in range(201):
			t = i / 200
			cx, cy = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
			for side in (-lineWidth * 0.5, 0.0, lineWidth * 0.5):
				px, py = cx - math.sin(angle) * side, cy + math.cos(angle) * side
				assert (int(px // 96), int(py // 96)) in cells


def test_a_body_that_cannot_be_asked_for_does_not_stall_the_others():
	"""A trail with nothing inside the window was `due` for a body whose box was empty, so no picture of any trail was ever asked for again."""
	sim = _sim()
	clock = sim.Clock()
	sky, view = sim.makeDriver(clock)
	try:
		# one aircraft far outside the window, one across it
		outside = sim.Plane('OUT1', 0.0, 200.0, 90.0, 450.0, clock.t - 600.0)  # (the trail of the first to be heard of has nothing in the window)
		across = sim.Plane('IN1', -30.0, 4.0, 90.0, 450.0, clock.t + 60.0)
		trace, _ = sim.run(7.0, planes=[outside, across], radius=300.0, glitches=False, sky=sky, clock=clock)
		values = [v for _, v in trace.samples['IN1'] if v is not None]
		assert values and sum(values) / len(values) > 0.9
	finally:
		sim.restore(sky)


@pytest.mark.parametrize('seed', [1])
def test_traffic_does_not_make_trails_blink(seed):
	"""The whole thing: seven flights through the real driver for 14 simulated minutes, slots reshuffled as they pass, a poll with a slot's path
	empty, a poll with no planes at all. Every trail is whole (a painted pixel within 2 px of its true path) whenever it is looked at."""
	sim = _sim()
	trace, sky = sim.run(14.0, seed)
	try:
		assert all(not events for events in trace.blinks().values()), sim.report(trace)
		for name, rows in trace.samples.items():
			values = [v for _, v in rows if v is not None]
			assert values, name
			assert sum(values) / len(values) > 0.97, (name, sum(values) / len(values))
			assert min(values) > 0.6, (name, min(values))
		assert trace.bodyLosses <= 0.01 * trace.bodyChecks
	finally:
		sim.restore(sky)


def test_a_gone_aircrafts_track_is_forgotten_when_its_trail_has_run_out(clock):
	"""A busy sky left a ghost behind every plane for the longest life of all (26 minutes), and each was walked at every trail frame: the tick cost climbed
	for half an hour. A track goes when its own trail has nothing left to draw."""
	source = _source(humidity=0.0)  # a short life
	now = clock['t']
	source.planes = [_row(encodePath(_fixes(now, 120.0), now), now, 'GONE1')]
	list(source._trailGroups(1280, 800))
	track = source._tracks['GONE1']
	assert track.life is not None and track.life < skysource.TRACK_KEEP
	source.planes = []
	clock['t'] += 5.0
	list(source._trailGroups(1280, 800))
	assert 'GONE1' in source._tracks, 'its trail is still in the sky'
	clock['t'] += track.life + 30.0
	list(source._trailGroups(1280, 800))
	assert 'GONE1' not in source._tracks


def test_the_tracks_are_bounded_in_a_busy_sky(clock):
	"""Hundreds of callsigns passing by never leave more than `MAX_TRACKS` remembered, however long their trails last, and the live ones stay."""
	source = _source(humidity=1.0)
	for i in range(3 * skysource.MAX_TRACKS):
		now = clock['t']
		source.planes = [_row(encodePath(_fixes(now, 60.0), now), now, f'FL{i:03d}')]
		list(source._trailGroups(1280, 800))
		clock['t'] += 20.0
	assert len(source._tracks) <= skysource.MAX_TRACKS
	assert f'FL{3 * skysource.MAX_TRACKS - 1:03d}' in source._tracks


def test_a_trail_far_outside_the_window_is_not_built(clock):
	source = _source()
	now = clock['t']
	fixes = [(t, 90.0, d + 300.0) for t, _, d in _fixes(now, 120.0)]
	source.planes = [_row(encodePath(fixes, now), now, 'FAR1')]
	assert list(source._trailGroups(1280, 800)) == []
	source.planes = [_row(encodePath(_fixes(now, 120.0), now), now, 'NEAR1')]
	assert [g.key for g in source._trailGroups(1280, 800)] == ['NEAR1']


def test_nothing_is_tracked_while_the_sky_is_off(clock):
	"""`sky: false` (WeatherMap): the plane rows are not read, no track is made and the trail timer stays stopped."""
	source = _source()
	source._skyIsOff = lambda: True
	now = clock['t']
	source.planes = [_row(encodePath(_fixes(now, 120.0), now), now, 'OFF1')]
	list(source._trailGroups(1280, 800))
	assert source._tracks
	source._readAircraft()
	assert not source._tracks and not source.planes and not source._trailTimer.isActive()
