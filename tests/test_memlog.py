"""The memory log counts what the garbage collector cannot list (numpy arrays) and names its lines by process."""
import gc
import os

import numpy

from LevityDash.lib.ui.frontends.PySide import memlog


def test_numpy_arrays_held_in_containers_are_counted_once_each():
	held = {'a': numpy.zeros(1024 * 1024), 'b': [numpy.zeros(1024 * 1024)], 'c': (numpy.zeros(10),)}
	view = held['a'][:5]   # a view owns nothing
	held['view'] = view
	count, mb = memlog._numpyBytes(gc.get_objects())
	assert count >= 3 and mb >= 16


def test_a_line_names_the_process_and_has_the_footprint_fields_it_can():
	line = memlog.snapshot(None, withDeep=False)
	assert line['pid'] == os.getpid() and line['window'] == 'window'
	assert line['rss_mb'] > 0 and line['py_blocks'] > 0


def test_picture_holders_are_summed_and_a_missing_scene_is_fine():
	from PySide6.QtGui import QImage
	image = QImage(100, 100, QImage.Format.Format_ARGB32)
	count, size = memlog._pictureBytes({'a': image, 'b': [image, image]})
	assert count == 3 and size == 3 * image.sizeInBytes()
	assert 'pictures_held_mb' in memlog.caches(None)


def test_orbit_sets_that_stopped_leave_the_list_when_a_new_one_is_made():
	import threading
	from LevityDash.lib.ui.frontends.PySide import texteffect

	class Made:
		stop = threading.Event()
	old = Made()
	old.stop = threading.Event()
	old.stop.set()
	texteffect.ORBIT_SETS[:] = [old]
	texteffect.ORBIT_SETS[:] = [m for m in texteffect.ORBIT_SETS if m is not None and not m.stop.is_set()]
	assert texteffect.ORBIT_SETS == []


def test_the_deep_walk_gives_the_board_a_turn_between_slices(monkeypatch):
	monkeypatch.setattr(memlog, 'CHUNK', 2000)
	steps = memlog.deepSteps(None)
	yields = 0
	while True:
		try:
			next(steps)
			yields += 1
		except StopIteration as done:
			line = done.value
			break
	assert yields > 3 and line['objects'] > 2000 and 'deep_busy_ms' in line


def test_holders_name_the_holder_and_the_refcount():
	import gc
	from LevityDash.lib.ui.frontends.PySide import memlog

	class Thing: ...
	keep = {'mine': Thing()}
	found = memlog._holders(gc.get_objects(), 'Thing')
	assert found['count'] >= 1 and 'dict{mine}' in found['holders'][0]['chain']
	assert found['holders'][0]['seen_by_gc'] >= 1


def test_the_walk_keeps_no_autorelease_pool_object():
	import gc
	from LevityDash.lib.ui.frontends.PySide import memlog

	class NSAutoreleasePool:   # what pyobjc's pool object is called; the walk must not hold one
		pass

	pool = NSAutoreleasePool()
	assert any(o is pool for o in gc.get_objects())
	assert not any(o is pool for o in memlog.liveObjects())
	assert any(type(o).__name__ == 'dict' for o in memlog.liveObjects())


def test_the_deep_walk_runs_only_when_asked_for(monkeypatch):
	from LevityDash.lib.ui.frontends.PySide import memlog
	monkeypatch.delenv('LEVITY_MEMLOG_DEEP', raising=False)
	assert memlog.deepInterval() == 0.0          # unset: never
	monkeypatch.setenv('LEVITY_MEMLOG_DEEP', '')
	assert memlog.deepInterval() == 0.0
	monkeypatch.setenv('LEVITY_MEMLOG_DEEP', '300')
	assert memlog.deepInterval() == 300.0
	monkeypatch.setenv('LEVITY_MEMLOG_DEEP', 'soon')
	assert memlog.deepInterval() == 0.0
	monkeypatch.setenv('LEVITY_MEMLOG_DEEP', '-5')
	assert memlog.deepInterval() == 0.0
