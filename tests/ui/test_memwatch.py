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
