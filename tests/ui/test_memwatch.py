"""`LEVITY_MEMWATCH` writes a numbered report with every section, and nothing happens unset."""
import numpy
import pytest
from PySide6.QtGui import QImage

from LevityDash.lib.ui.frontends.PySide import memwatch


def test_unset_installs_nothing(monkeypatch):
	monkeypatch.delenv('LEVITY_MEMWATCH', raising=False)
	assert memwatch.install(object()) is None


def test_report_sections(dashboard, tmp_path, monkeypatch):
	import tracemalloc
	monkeypatch.setenv('LEVITY_MEMWATCH', str(tmp_path))
	monkeypatch.setenv('LEVITY_MEMWATCH_EVERY', '0')
	watch = memwatch.install(dashboard.view)
	try:
		assert watch is not None and watch.every == 0
		watch.timer.stop()
		first = watch.write()
		keep = [numpy.zeros((7000, 7000), 'uint8'), QImage(200, 100, QImage.Format_RGB32)]
		second = watch.write()
		assert first.name.endswith('-1.txt') and second.name.endswith('-2.txt')
		assert first.name.startswith('memwatch-')
		text = second.read_text()
		for section in ('RSS ', 'tracemalloc total', '== tracemalloc: top 30', '== gc objects by type: top 40', 'QImage: ', 'QPixmap: ',
		                'numpy ndarray: ', 'largest ndarrays', 'largest QImages', '200x100'):
			assert section in text, section
		assert '(7000, 7000)' in text, text
		assert 'memwatch failed' not in text
		del keep
	finally:
		watch.timer.stop()
		if tracemalloc.is_tracing():
			tracemalloc.stop()


def test_histogram_groups_pictures_by_holder_and_size(tmp_path, monkeypatch):
	"""A family of small pictures held by one container is one line of the report, with a hint at its owner."""
	import gc
	from PySide6.QtGui import QImage, QPixmap
	from LevityDash.lib.ui.frontends.PySide import memwatch

	class Owner:
		def __init__(self):
			self.cache = {i: QPixmap(40, 40) for i in range(7)}

	owner = Owner()
	pixmaps = [p for p in gc.get_objects() if isinstance(p, QPixmap)]
	lines = memwatch._histogram(pixmaps, gc.get_objects(), lambda p: (p.width(), p.height()), memwatch._qpixmapBytes)
	text = '\n'.join(lines)
	assert '7 x' in text and 'dict' in text and '[<=64px]' in text
	assert 'Owner' in text, text
	assert owner.cache


def test_a_process_with_no_dashboard_names_its_file_and_can_skip_tracemalloc(tmp_path, monkeypatch):
	from LevityDash.lib.ui.frontends.PySide import memwatch
	monkeypatch.setenv('LEVITY_MEMWATCH', str(tmp_path))
	monkeypatch.setenv('LEVITY_MEMWATCH_TRACE', '0')
	watch = memwatch.install(None, 'skyservice')
	assert watch is not None and not watch.trace
	path = watch.write()
	assert path is not None and path.name.endswith('-skyservice-1.txt')
	text = path.read_text()
	assert 'QPixmap histogram' in text and 'tracemalloc off' in text
	watch.timer.stop()
