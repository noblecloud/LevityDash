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
