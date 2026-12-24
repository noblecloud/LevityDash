"""`plot: {type: bar | violin}` builds a filled plot; any other `type` stays a line."""
import pytest


def test_type_picks_the_plot_class():
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import BarPlot, LinePlot, plotClassFor, ViolinPlot

	assert plotClassFor({'type': 'violin'}) is ViolinPlot
	assert plotClassFor({'type': 'bar'}) is BarPlot
	assert plotClassFor({'type': 'Bar-Graph'}) is BarPlot
	assert plotClassFor({'type': 'plot'}) is LinePlot
	assert plotClassFor({}) is LinePlot
	assert plotClassFor(None) is LinePlot


@pytest.mark.parametrize('raw, expected', [('80%', 0.8), (0.5, 0.5), (3, 1.0), ('1%', 0.05)])
def test_bar_width_reads_a_share(raw, expected):
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import BarPlot

	assert BarPlot.statefulItems['width'].decodeValue(raw, None) == pytest.approx(expected)


def test_a_loaded_line_plot_becomes_a_bar_plot_when_its_type_changes(dashboard):
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import BarPlot, GraphItemData, LinePlot

	items = [i for i in dashboard.scene.items() if isinstance(i, LinePlot)]
	assert items, 'expected the seeded dashboard to contain a line plot'
	data: GraphItemData = items[0].data
	GraphItemData.graphic.setState(data, {'type': 'bar'})
	assert isinstance(data.graphic, BarPlot)
	assert data.graphic.scene() is not None
	assert items[0].scene() is None


@pytest.mark.parametrize('raw, seconds', [('1h', 3600), ('30min', 1800), ('1d', 86400), (2, 7200), ('90 m', 5400)])
def test_violin_bucket_reads_a_duration(raw, seconds):
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import ViolinPlot

	assert ViolinPlot.statefulItems['bucket'].decodeValue(raw, None) == seconds


def test_violin_bucket_rejects_nonsense():
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import ViolinPlot

	with pytest.raises(ValueError):
		ViolinPlot.statefulItems['bucket'].decodeValue('soon', None)


def test_area_names_pick_the_area_plot():
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import AreaPlot, BarPlot, plotClassFor

	for name in ('area', 'Area', 'areas', 'area-plot', 'filled'):
		assert plotClassFor({'type': name}) is AreaPlot
	assert AreaPlot.statefulItems['base'] is not None
	assert BarPlot.statefulItems['base'] is not None


def test_a_loaded_line_plot_becomes_an_area_plot_that_rises_from_its_base(dashboard):
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import AreaPlot, GraphItemData, LinePlot

	items = [i for i in dashboard.scene.items() if isinstance(i, LinePlot)]
	assert items, 'expected the seeded dashboard to contain a line plot'
	data: GraphItemData = items[0].data
	GraphItemData.graphic.setState(data, {'type': 'area', 'base': 12})
	assert isinstance(data.graphic, AreaPlot)
	assert data.graphic.valueAnchor() == 12


def test_band_names_pick_the_band_plot():
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import BandPlot, plotClassFor

	for name in ('band', 'Bands', 'band-plot', 'range'):
		assert plotClassFor({'type': name}) is BandPlot
	assert BandPlot.statefulItems['to'].decodeValue(' wind.speed ', None) == 'wind.speed'
	assert BandPlot.statefulItems['to'].decodeValue(None, None) is None


def test_a_band_with_no_partner_draws_nothing(dashboard):
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import BandPlot, GraphItemData, LinePlot
	import numpy as np

	items = [i for i in dashboard.scene.items() if isinstance(i, LinePlot)]
	data: GraphItemData = items[0].data
	GraphItemData.graphic.setState(data, {'type': 'band', 'to': 'no.such.key'})
	assert isinstance(data.graphic, BandPlot)
	assert data.graphic._shapes(np.array([0.0, 1.0]), np.array([1.0, 2.0])).elementCount() == 0


def test_a_rotated_pin_turns_its_glyph_by_the_value():
	import numpy as np
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import PIN_DEFAULTS, pinPath

	times = np.array([0.0, 100.0])
	xs, ys = np.array([0.0, 100.0]), np.array([50.0, 50.0])
	config = {**PIN_DEFAULTS, 'glyph': 'fa:arrow-up', 'rotate': 0.0, 'size': 20, 'offset': 0.0}
	up = pinPath(times, xs, ys, np.array([50.0]), [0.0], config, 96).boundingRect()
	right = pinPath(times, xs, ys, np.array([50.0]), [90.0], config, 96).boundingRect()
	assert up.height() > up.width()
	assert right.width() > right.height()
	assert pinPath(times, xs, ys, np.array([50.0]), ['north'], config, 96).isEmpty()


def test_fill_reads_true_a_number_or_a_mapping():
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import LinePlot

	decode = LinePlot.statefulItems['fill'].decodeValue
	assert decode(None, None) is None
	assert decode(False, None) is None
	assert decode(True, None) == {'opacity': 0.25, 'base': None, 'fade': False}
	assert decode(0.4, None) == {'opacity': 0.4, 'base': None, 'fade': False}
	assert decode({'opacity': 3, 'base': 50}, None) == {'opacity': 1.0, 'base': 50.0, 'fade': False}
	assert decode({'fade': True}, None) == {'opacity': 0.25, 'base': None, 'fade': True}


def test_a_line_fill_holds_the_axis_to_its_base(dashboard):
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import GraphItemData, LinePlot

	items = [i for i in dashboard.scene.items() if isinstance(i, LinePlot)]
	data: GraphItemData = items[0].data
	GraphItemData.graphic.setState(data, {'type': 'plot', 'fill': {'opacity': 0.3, 'base': 12}})
	assert data.graphic.valueAnchor() == 12
	GraphItemData.graphic.setState(data, {'type': 'plot', 'fill': True})
	assert data.graphic.valueAnchor() is None


def test_pins_only_on_the_turns_of_the_line():
	import numpy as np
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import PIN_DEFAULTS, extremeTimes, LinePlot, pinPath

	times = np.arange(0.0, 25.0)
	ys = -np.sin(times / 24 * 4 * np.pi) * 40 + 60  # two highs, two lows
	assert len(extremeTimes(times, ys, 'peaks', 0.15)) == 2
	assert len(extremeTimes(times, ys, 'extremes', 0.15)) == 4
	assert extremeTimes(times, np.full(25, 5.0), 'extremes', 0.15) == []
	assert extremeTimes(times, ys + np.random.default_rng(0).normal(0, 0.5, 25), 'peaks', 0.5) != []
	decode = LinePlot.statefulItems['pins'].decodeValue
	assert decode({'key': 'k', 'only': 'highs'}, None)['only'] == 'peaks'
	with pytest.raises(ValueError):
		decode({'key': 'k', 'only': 'sideways'}, None)
	config = {**PIN_DEFAULTS, 'only': 'extremes', 'size': 12, 'offset': 0.0, 'spacing': 0.0}
	path = pinPath(times, times * 10, ys, times, [str(i) for i in times], config, 96)
	assert not path.isEmpty()


def _hourlyFrom(times, xs, ys, align='center'):
	from types import SimpleNamespace

	import numpy as np
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import BarPlot

	fake = SimpleNamespace(data=SimpleNamespace(data=(np.array(times, float), None)), _align=align)
	fake._foldHours = lambda *a: BarPlot._foldHours(fake, *a)
	return BarPlot._hourly(fake, np.array(xs, float), np.array(ys, float))


def test_minutely_samples_fold_into_one_bar_per_hour():
	# 3 hours of per-minute rows at 1 px a minute, then three hourly forecast rows stamped at their hour's end
	minutes = [h * 3600 + m * 60 for h in range(3) for m in range(60)]
	coarse = [3 * 3600 + 3600 * k for k in range(1, 4)]
	times = minutes + coarse
	xs = [t / 60 for t in times]
	ys = [10.0 if t < 3600 else 20.0 for t in minutes] + [30.0, 40.0, 50.0]
	centres, means, slot = _hourlyFrom(times, xs, ys, align='end')
	assert slot == pytest.approx(60)
	# hours 0-2 from the minutes; the forecast row stamped 04:00 covers 03:00-04:00 (`end`)
	assert list(means) == [10.0, 20.0, 20.0, 30.0, 40.0, 50.0][:len(means)]
	assert len(means) == 6
	assert list(centres) == pytest.approx([30 + 60 * k for k in range(6)])


def test_an_hourly_series_is_left_to_the_usual_path():
	times = [3600.0 * k for k in range(10)]
	assert _hourlyFrom(times, [k * 60 for k in range(10)], [1.0] * 10) is None



def test_two_sources_rows_at_one_hour_stamp_are_not_taken_for_fine_samples():
	"""OpenMeteo and PirateWeather both stamp the hour: equal times are not minute-level readings, so those hours stay on the `align` grid."""
	import numpy as np
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import BarPlot

	class Fake: pass
	fake = Fake()
	fake._align = 'end'
	hours = np.arange(10, 16) * 3600.0
	times = np.sort(np.concatenate([hours, hours]))
	values = np.tile([2.0, 4.0], 6)
	got, (means,) = BarPlot._foldHours(fake, times, values) or (None, (None,))
	assert got is None  # a plain hourly series: left to the usual path
