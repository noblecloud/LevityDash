"""`font-axes`: a label's variable-font axes follow the value it shows."""
from pathlib import Path

import pytest
import yaml
from PySide6.QtGui import QFont, QFontMetricsF
from PySide6.QtTest import QTest

from LevityDash.lib.ui.font_axes import FontAxes, decodeFontAxes
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
from unitcorn.temperature import Temperature

SPEC = {'range': ['20°F', '95°F'], 'wght': [500, 800], 'ROND': [0, 100]}
ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / 'src/LevityDash/resources/example-config/templates/dashboards/OpenMeteo.levity'


def _shipped_axes() -> FontAxes:
	"""The `font-axes` the shipped temperature template writes on its readings."""
	def walk(node):
		if isinstance(node, dict):
			if 'font-axes' in node:
				yield node['font-axes']
			for value in node.values():
				yield from walk(value)
		elif isinstance(node, list):
			for value in node:
				yield from walk(value)

	specs = list(walk(yaml.safe_load(TEMPLATE.read_text())))
	assert specs, 'the template no longer sets font-axes on its readings'
	return FontAxes(specs[0])


def test_the_shipped_temperature_axes_thin_out_steadily_through_the_cold_half():
	"""The look Neal asked for: hot heavy and round, cold lean and sharp, with every cold reading on the scale.

	The old range began at 20°F with `wght` 500 (Allo's Medium), so every reading at or below freezing was drawn at
	one fixed, medium weight - cold never thinned, and -10°F and 10°F were the same number twice.
	"""
	axes = _shipped_axes()
	span = [-10, 0, 10, 32, 50, 70, 90]
	got = [axes.resolve(Temperature.Fahrenheit(v)) for v in span]
	for axis in ('wght', 'ROND', 'corner'):
		values = [reading[axis] for reading in got]
		assert values == sorted(values), f'{axis} falls as it warms: {values}'
		assert len(set(values)) == len(values), f'{axis} is flat between two cold readings (clamped): {values}'
	assert got[0]['wght'] <= 400, f"the cold end is not thin: {got[0]['wght']}"
	assert got[-1]['wght'] >= 700, f"the hot end is not heavy: {got[-1]['wght']}"
	assert got[0]['corner'] == 0 and got[-1]['corner'] > 0.03, 'roundness must go from none to visible'


def test_a_reading_below_the_range_still_clamps_at_its_ends():
	axes = _shipped_axes()
	cold, bit_colder = axes.resolve(Temperature.Fahrenheit(-10)), axes.resolve(Temperature.Fahrenheit(-40))
	assert cold == bit_colder
	assert axes.resolve(Temperature.Fahrenheit(0))['wght'] > cold['wght']


def test_the_cold_end_is_light_but_not_a_hairline(dashboard):
	"""Neal's rule: no hairline numbers. Allo's Thin (100) is one; the shipped floor must stay well above it."""
	floor = _shipped_axes().resolve(Temperature.Fahrenheit(-40))['wght']
	assert floor >= 250, f'the cold end is {floor}, close to Allo’s 100 hairline'

	def stem(weight: float) -> float:
		font = QFont('Allo Variable')
		font.setPixelSize(200)
		font.setVariableAxis(QFont.Tag('wght'), weight)
		return QFontMetricsF(font).tightBoundingRect('I').width()

	assert stem(floor) >= 2.5 * stem(100), f'a {floor} stem is {stem(floor)}, a hairline is {stem(100)}'
	assert stem(floor) / 200 >= 0.05, 'the thin end is under a twentieth of an em and would not read across a room'


def test_ends_and_middle():
	axes = FontAxes(SPEC)
	assert axes.resolve(Temperature.Fahrenheit(20)) == {'wght': 500, 'ROND': 0}
	assert axes.resolve(Temperature.Fahrenheit(95)) == {'wght': 800, 'ROND': 100}
	mid = axes.resolve(Temperature.Fahrenheit(57.5))
	assert mid == {'wght': 650, 'ROND': 50}


def test_clamped_and_unclamped():
	assert FontAxes(SPEC).resolve(Temperature.Fahrenheit(-40)) == {'wght': 500, 'ROND': 0}
	assert FontAxes({**SPEC, 'clamp': False}).resolve(Temperature.Fahrenheit(132.5))['ROND'] == 150


def test_range_unit_is_converted_to_the_value_unit():
	axes = FontAxes(SPEC)
	assert axes.resolve(Temperature.Celsius(35))['ROND'] == 100  # 95 F
	assert axes.resolve(Temperature.Celsius(-6.6666667))['ROND'] == 0  # 20 F


def test_plain_numbers_and_strings():
	axes = FontAxes({'range': [0, 10], 'weight': [100, 200]})
	assert axes.resolve(5) == {'wght': 150}
	assert axes.resolve('10') == {'wght': 200}


def test_no_number_leaves_font_or_fallback():
	assert FontAxes(SPEC).resolve('n/a') == {}
	assert FontAxes(SPEC).resolve(None) == {}
	assert FontAxes({**SPEC, 'fallback': {'wght': 500}}).resolve(None) == {'wght': 500}


def test_fixed_axis_and_own_range():
	axes = FontAxes({'opsz': 32, 'ROND': {'from': 0, 'to': 100, 'range': [0, 50]}})
	assert axes.resolve(25) == {'opsz': 32, 'ROND': 50}


def test_aliases():
	axes = FontAxes({'range': [0, 1], 'round': [0, 100], 'weight': 400})
	assert axes.resolve(1) == {'ROND': 100, 'wght': 400}


@pytest.mark.parametrize('spec', [
	{}, {'wght': [1, 2]}, {'range': [1, 1], 'wght': [1, 2]}, {'range': [0, 1], 'bogus': [1, 2]},
	{'range': [0, 1], 'wght': [1]}, {'range': [0, 1], 'wght': [1, 2], 'clamp': 'yes'}, 'wght', [1],
])
def test_bad_specs(spec):
	with pytest.raises((ValueError, TypeError)):
		decodeFontAxes(spec)


def test_off():
	assert decodeFontAxes(None) is None and decodeFontAxes(False) is None


@pytest.fixture
def sandbox(dashboard):
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '60%', 'height': '60%'})
	yield box
	if box.scene() is not None:
		box.scene().removeItem(box)


def test_text_font_takes_the_axes(dashboard, sandbox):
	def item(text, **extra):
		return {'type': 'text', 'text': text, 'font-axes': {'range': [0, 100], 'wght': [100, 900], 'ROND': [0, 100]}, **extra}
	sandbox.state = {'items': [item('0'), item('100'), item('50')]}
	for _ in range(6):
		QTest.qWait(20)
		dashboard.app.processEvents()
	got = {i.text: i for i in sandbox.scene().items() if isinstance(i, Text) and sandbox.isAncestorOf(i)}
	assert got['0']._fontAxes is not None
	tag = QFont.Tag
	assert got['0'].font().variableAxisValue(tag('wght')) == 100
	assert got['100'].font().variableAxisValue(tag('wght')) == 900
	assert got['50'].font().variableAxisValue(tag('ROND')) == 50


def test_corner_is_a_pseudo_axis():
	axes = FontAxes({'range': [0, 100], 'wght': [500, 800], 'corner': [0, 0.05]})
	assert axes.resolve(50) == {'wght': 650, 'corner': 0.025}
	assert FontAxes({'range': [0, 1], 'corners': [0, 0.04]}).resolve(1) == {'corner': 0.04}


def test_corner_is_baked_into_the_path_and_the_font_is_lighter(dashboard, sandbox):
	sandbox.state = {'items': [{'type': 'text', 'text': '100', 'font': 'Allo Variable', 'font-axes': {
		'range': [0, 100], 'wght': [500, 800], 'corner': [0, 0.05]}}, {'type': 'text', 'text': '0', 'font': 'Allo Variable',
		'font-axes': {'range': [0, 100], 'wght': [500, 800], 'corner': [0, 0.05]}}, {'type': 'text', 'text': '100',
		'font': 'Allo Variable', 'font-axes': {'range': [0, 100], 'wght': [500, 800], 'corner': [0, 0]}}]}
	for _ in range(6):
		QTest.qWait(20)
		dashboard.app.processEvents()
	got = [i for i in sandbox.scene().items() if isinstance(i, Text) and sandbox.isAncestorOf(i)]
	round_item = next(i for i in got if i.text == '100' and i._cornerEm() > 0)
	plain_item = next(i for i in got if i.text == '100' and i._cornerEm() <= 0)
	cold = next(i for i in got if i.text == '0')
	for item in (round_item, plain_item, cold):
		item._update_path()
	# the rounding is part of the path now, so nothing is restroked with a pen on every repaint
	assert round_item._cornerBaked is True
	assert round_item.pen().style().name == 'NoPen'
	assert cold.pen().style().name == 'NoPen' and cold._cornerBaked is False
	# the baked outline widens the glyphs, as the pen did
	assert round_item.path().boundingRect().width() > plain_item.path().boundingRect().width()
	tag = QFont.Tag
	# the stroke thickens each stem, so the font itself is lighter than the 800 asked for
	assert round_item.font().variableAxisValue(tag('wght')) < 800
	assert plain_item.font().variableAxisValue(tag('wght')) == 800
	assert cold.font().variableAxisValue(tag('wght')) == 500
