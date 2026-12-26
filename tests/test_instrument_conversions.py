"""The instruments convert a measurement once, however many of them read it and however often they paint."""
import unitcorn as wu

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments import forecastdata


def test_a_conversion_is_made_once_per_class_and_number(monkeypatch):
	monkeypatch.setattr(forecastdata, '_made', {})
	made = []
	ask = lambda raw, which='x': forecastdata.remember(which, raw, lambda r: made.append(r) or float(r) + 1)
	F, C = wu.temperature.Fahrenheit, wu.temperature.Celsius
	assert ask(F(50)) == ask(F(50)) == 51 and len(made) == 1
	ask(C(50))
	ask(F(50), 'y')
	assert len(made) == 3


def test_it_does_not_grow_without_end(monkeypatch):
	monkeypatch.setattr(forecastdata, '_made', {('old', int, float(i)): i for i in range(20001)})
	assert forecastdata.remember('x', 2.0, lambda r: 'new') == 'new' and len(forecastdata._made) == 1
