"""The thermal playground's pure parts: look selection, the numeral, the scenarios, settings (no window; offscreen-safe)."""
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip('PySide6')

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src' / 'LevityDash' / 'devtools'))

from LevityDash.lib.ui.lava_ice import LavaIce, read  # noqa: E402
from LevityDash.lib.ui.thermal_state import State, iceEnd, stateAt  # noqa: E402

import thermal_playground as tp  # noqa: E402


@pytest.fixture(scope='module')
def offscreen():
	"""No display: an offscreen QApplication for the Qt-touching bits, no window is shown."""
	os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
	from PySide6.QtWidgets import QApplication
	return QApplication.instance() or QApplication([])


def test_look_selection_across_temperatures():
	# The playground's spec is the board's `lava-ice: {stone: true}` with the default anchors.
	spec = LavaIce(stone=True)
	assert tp.SPEC == spec
	assert (tp.LAVA_F, tp.ICE_F) == pytest.approx((86.0, iceEnd(spec.span)))
	assert tp.ICE_F == pytest.approx(13.7231, abs=1e-3)     # the table's 14 °F anchor mapped through 1..30 °C
	for f in (110.0, 98.0, 90.0, 86.0):
		assert tp.lookFor(f) == 'lava', f
		assert read(tp.textAt(f), (f - 32) / 1.8, spec).look == 'lava', f
	for f in (85.99, 85.0, 84.0, 62.0, 46.0, 44.0):
		assert tp.lookFor(f) == 'rock', f
		assert read(tp.textAt(f), (f - 32) / 1.8, spec).look == 'rock', f
	for f in (43.0, 28.0, 20.0, 14.0, tp.ICE_F + 0.01):
		assert tp.lookFor(f) == 'stone', f
		assert read(tp.textAt(f), (f - 32) / 1.8, spec).look == 'stone', f
	for f in (tp.ICE_F - 0.01, 13.5, 12.0, 8.0, 0.0, -5.0, -10.0):
		assert tp.lookFor(f) == 'ice', f
		assert read(tp.textAt(f), (f - 32) / 1.8, spec).look == 'ice', f


def test_state_channels_at_26_62_84():
	spec = tp.SPEC
	for t in (26, 62, 84):
		state = stateAt((t - 32) / 1.8, spec.span)
		values = state.values()
		assert len(values) == 12 and len(tp.CHANNELS) == 12, t
		assert all(0.0 <= v <= 1.0 for v in values), t
		assert any(v > 0 for v in values), t
		assert tuple(tp.stateForReading(tp.readingFor(t))) == values, t
	assert stateAt((62 - 32) / 1.8, spec.span) == State(0.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 1.0)
	assert stateAt((84 - 32) / 1.8, spec.span).molten > 0.9
	assert stateAt((26 - 32) / 1.8, spec.span).rime > 0.5 and stateAt((26 - 32) / 1.8, spec.span).skin > 0.3
	# the dual bake and cross-dissolve window near the lava end
	assert tp.hotBlend(82.0) == 0.0
	assert tp.hotBlend(84.0) == pytest.approx(0.5)
	assert tp.hotBlend(86.0) == 1.0


def test_numeral_text_follows_temperature():
	for f, text in ((98, '98°'), (90, '90°'), (62.0, '62°'), (62.4, '62°'), (14, '14°'), (12, '12°'), (8, '8°'), (0, '0°'), (-5, '-5°'), (109.6, '110°')):
		assert tp.textAt(f) == text, f
		reading = tp.readingFor(f)
		assert reading is not None and reading.number == tp.numberAt(f), f
		assert f'{reading.number}{reading.sign}' == text, f


def test_scenario_list_is_valid():
	assert tp.SCENARIOS == (98, 90, 84, 62, 46, 28, 14, 8, -5)
	assert len(set(tp.SCENARIOS)) == len(tp.SCENARIOS)
	expected = {98: 'lava', 90: 'lava', 84: 'rock', 62: 'rock', 46: 'rock', 28: 'stone', 14: 'stone', 8: 'ice', -5: 'ice'}
	for t in tp.SCENARIOS:
		assert tp.LOW <= t <= tp.HIGH, t
		reading = tp.readingFor(t)
		assert reading is not None, t
		assert reading.look == expected[t] == tp.lookFor(t), t
	assert list(tp.GROUNDS) == ['grid', 'night', 'day', 'card']
	assert set(tp.CHANNELS) == {'molten', 'crust', 'matte', 'damp', 'beads', 'drip', 'rime', 'crackWiden', 'skin', 'core', 'clarity', 'thaw'}


def test_settings_round_trip(offscreen):
	text = tp.settingsText(84.0, 'night')
	assert f'temperature: 84' in text and 'ground: night' in text
	found = tp.parseSettings(text)
	assert found == {'temperature': 84.0, 'ground': 'night'}
	assert tp.settingsText(found['temperature'], found['ground']) == text
	assert tp.parseSettings(tp.settingsText(-5.5, 'card')) == {'temperature': -5.5, 'ground': 'card'}
	assert tp.parseSettings('temperature: 62\nground: grid\nmode: x') == {'temperature': 62.0, 'ground': 'grid'}
	assert tp.parseSettings('ground: day') == {'ground': 'day'}
	assert tp.parseSettings('') == {}
	with pytest.raises(ValueError):
		tp.parseSettings('temperature: 200')
	with pytest.raises(ValueError):
		tp.parseSettings('temperature: warm')
	with pytest.raises(ValueError):
		tp.parseSettings('ground: lava')
