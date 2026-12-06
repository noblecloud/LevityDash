"""A cascade of layers: several series of one quantity, one above the other, high behind low.

Cloud at three heights and soil at four depths are each one quantity measured at several levels. Drawn on
one scale, a set that sits at zero collapses to a single line on the floor. A `layers:` list gives each level
its own slice of the figure -- lifted a share of the height, scaled into what is left, empty layers faded --
so the card always reads as several layers (task 08).
"""
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QPainterPath

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import Figure, Plot


def _decode(value):
	return Plot.statefulItems['cascade'].decodeValue(value, None)


def test_cascade_is_a_share_of_the_plot_height():
	assert _decode(0.12) == pytest.approx(0.12)
	assert _decode('12%') == pytest.approx(0.12)
	assert _decode('0.25') == pytest.approx(0.25)
	assert _decode(0) == 0.0


def test_cascade_cannot_lift_a_layer_off_the_figure():
	assert _decode(3.0) == pytest.approx(0.9)
	assert _decode('-1') == 0.0
	assert _decode(None) is None and _decode(False) is None


def test_layers_become_plots_bottom_first():
	items = Figure._layersToItems([
		{'key': 'environment.clouds.cover.low', 'color': '$info'},
		{'key': 'environment.clouds.cover.mid', 'color': '$muted'},
		{'key': 'environment.clouds.cover.high', 'color': '$faint'},
	])

	assert list(items) == ['environment.clouds.cover.low', 'environment.clouds.cover.mid', 'environment.clouds.cover.high']
	low, mid, high = items.values()
	assert [i['plot']['cascade'] for i in (low, mid, high)] == pytest.approx([0.0, 0.1, 0.2])
	assert 'z' not in low and 'z' not in high, 'where a layer sits comes from the cascade, not the file'
	assert high['plot']['color'] == '$faint'
	assert low['plot']['fill'] == {'opacity': 0.22, 'fade': True}
	assert low['plot']['type'] == 'plot'


def test_a_layer_can_state_its_own_offset_and_skip_the_fill():
	items = Figure._layersToItems([
		{'key': 'environment.soil.temperature.temperature', 'color': '$good', 'offset': 0},
		{'key': 'environment.soil.temperature.6cm', 'color': '$info', 'offset': '15%', 'fill': None},
	])
	soil, deep = items.values()
	assert soil['plot']['cascade'] == 0
	assert deep['plot']['cascade'] == '15%'  # decoded by the plot property, as `cascade:` is
	assert 'fill' not in deep['plot']


def test_a_layer_needs_a_key():
	with pytest.raises(ValueError, match='key'):
		Figure._layersToItems([{'color': '$info'}])


def test_expand_layers_leaves_a_plain_figure_alone():
	state = {'figure': 'wind', 'environment.wind.speed.speed': {'plot': {'type': 'plot'}}}
	assert Figure.expandLayers(state) == state
	assert Figure.expandLayers({'layers': []}) == {}, 'an empty list is dropped, not written'


class _CascadeFake(Plot):
	"""A plot's cascade maths without a scene: only the figure rect and the data are read."""

	def __init__(self, offset, values=(1.0,), span=2.0):
		self._cascadeOffset = offset
		self.data = SimpleNamespace(hasData=True, data=(np.arange(len(values), dtype=float), np.asarray(values, dtype=float)))
		self.figure = SimpleNamespace(marginRect=QRectF(0, 10, 100, 50), dataValueRange=SimpleNamespace(range=span))


def _a_vertical_line(top=10.0, bottom=60.0) -> QPainterPath:
	path = QPainterPath()
	path.moveTo(0, top)
	path.lineTo(0, bottom)
	return path


def test_a_layer_rises_by_its_share_and_keeps_its_top():
	layer = _CascadeFake(0.12)
	path = layer.cascadePath(_a_vertical_line())

	assert path.elementAt(0).y == pytest.approx(10.0), 'the top of the layer must not move'
	assert path.elementAt(1).y == pytest.approx(60.0 - 0.12 * 50.0)


def test_a_layer_without_a_cascade_is_the_plain_line():
	plain = _CascadeFake(None)
	path = plain.cascadePath(_a_vertical_line())
	assert path.elementAt(1).y == pytest.approx(60.0)


def test_an_empty_layer_fades_away_but_stays_visible():
	assert _CascadeFake(0.2, values=(0.0, 0.0)).cascadeAlpha() == pytest.approx(0.2)
	assert _CascadeFake(0.2, values=(2.0, 2.0)).cascadeAlpha() == pytest.approx(1.0)
	assert _CascadeFake(0.2, values=(1.0,)).cascadeAlpha() == pytest.approx(0.6)


def test_a_plain_line_is_never_faded():
	assert _CascadeFake(None, values=(0.0,)).cascadeAlpha() == 1.0
