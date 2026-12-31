"""The dew and frost playground (`devtools/dew_playground.py`): the real model drives the scenario buttons and the QML loads clean.

The window itself (a Qt Quick view in a widget splitter) is exercised by `dew_playground.py --selftest`; this test keeps to the
model, the scenario scripts and the settings text so it stays fast and does not depend on a GPU or a display.
"""
import sys
from pathlib import Path

import pytest

pytest.importorskip('PySide6')
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src' / 'LevityDash' / 'devtools'))
import dew_playground as dp  # noqa: E402

REQUIRED = ('clear-calm', 'overcast', 'windy', 'air-frost', 'black-frost', 'heavy-hoar', 'dry-spread', 'frost-sunrise',
            'grey-still', 'dew-sunrise', 'rain', 'missing', 'frost-overcast')


def test_constants_match_weatherfeed():
	from LevityDash.lib.ui import weatherfeed
	assert dp.AUTO_ICE_MOST == weatherfeed.AUTO_ICE_MOST == 1.0    # full frosting at a heavy hoar
	assert dp.AUTO_DEW_MOST == weatherfeed.AUTO_DEW_MOST == 1.0    # full fine mist at a heavy dew
	assert dp.FROZEN_DEW_FROST == weatherfeed.FROZEN_DEW_FROST == 0.55
	assert weatherfeed.DEW_EVERY == 60.0


def test_the_briefs_cases_are_all_buttons():
	assert list(dp.SCENARIOS) == list(REQUIRED)
	for name, info in dp.SCENARIOS.items():
		assert info['label'] and info['title'], name
		assert dp.START <= info['hour'] <= dp.END, name
		program = dp.scenarioProgram(name)
		assert program and program[0]['from'] == dp.START, name


@pytest.mark.parametrize('name', REQUIRED)
def test_each_scenario_reaches_its_verdict_and_mode(name):
	info = dp.SCENARIOS[name]
	result = dp.evaluate(dp.scenarioProgram(name), info['hour'])
	assert result.cond.verdict == info['verdict'], (name, result.cond.reason)
	assert result.mode == info['mode'], name


def test_the_amounts_on_the_glass_follow_the_model():
	dewy = dp.evaluate(dp.scenarioProgram('clear-calm'), 29.5)
	assert dewy.glass[0] == pytest.approx(dp.AUTO_DEW_MOST) and dewy.glass[2] == 0.0      # heavy dew covers the pane, no frost
	hoar = dp.evaluate(dp.scenarioProgram('heavy-hoar'), 29.5)
	assert hoar.glass[2] == pytest.approx(dp.AUTO_ICE_MOST) and hoar.glass[0] == 0.0
	for name in ('overcast', 'windy', 'black-frost', 'dry-spread', 'rain'):
		result = dp.evaluate(dp.scenarioProgram(name), dp.SCENARIOS[name]['hour'])
		assert result.glass == (0.0, 0.0, 0.0), name
		assert result.state.water == 0.0, name
	black = dp.evaluate(dp.scenarioProgram('black-frost'), 29.5)
	assert black.mode == 'black frost' and black.state.ice == 0.0 and black.glass == (0.0, 0.0, 0.0)
	missing = dp.evaluate(dp.scenarioProgram('missing'), 29.5)
	assert missing.cond.cap == pytest.approx(0.5) and 0.0 < missing.glass[0] <= dp.AUTO_DEW_MOST * 0.5 + 1e-6
	rain = dp.evaluate(dp.scenarioProgram('rain'), 29.5)
	assert rain.rain > 0.4 and rain.mode == 'none'


def test_frost_burns_off_through_wet_beads_but_stays_under_overcast():
	wet = dp.evaluate(dp.scenarioProgram('frost-sunrise'), 32.0)
	assert wet.mode == 'dew' and wet.state.ice == 0.0 and wet.state.liquid > 0.1 and wet.glass[0] > 0.0
	gone = dp.evaluate(dp.scenarioProgram('frost-sunrise'), 34.0)
	assert gone.mode == 'none' and gone.state.water == 0.0
	early = dp.evaluate(dp.scenarioProgram('frost-overcast'), 30.0)
	stays = dp.evaluate(dp.scenarioProgram('frost-overcast'), 33.0)
	assert early.mode == 'hoar' and stays.mode == 'hoar'
	assert stays.state.ice == pytest.approx(early.state.ice) and stays.glass[2] > 0.2


def test_grey_still_morning_keeps_more_than_a_sunny_one():
	earlyGrey = dp.evaluate(dp.scenarioProgram('grey-still'), 31.0)
	earlySunny = dp.evaluate(dp.scenarioProgram('dew-sunrise'), 31.0)
	assert earlyGrey.state.water > 1.5 * earlySunny.state.water
	grey = dp.evaluate(dp.scenarioProgram('grey-still'), 31.5)
	sunny = dp.evaluate(dp.scenarioProgram('dew-sunrise'), 31.5)
	assert grey.mode == 'dew' and grey.state.water > 0.2
	assert sunny.mode == 'none' and sunny.state.water == 0.0


def test_a_minute_at_a_time_and_incremental_advance_agree():
	program = dp.scenarioProgram('clear-calm')
	full = dp.evaluate(program, 30.0)
	partial, _ = dp.advance(program, 24.0)
	later = dp.evaluate(program, 30.0, state=partial, fromHour=24.0)
	assert full.state.water == pytest.approx(later.state.water) and full.mode == later.mode
	assert full.state.minutes == pytest.approx(12 * 60)
	start = dp.evaluate(program, dp.START)
	assert start.state.water == 0.0 and start.state.minutes == 0.0


def test_the_settings_block_round_trips_and_bad_text_is_reported():
	program = dp.scenarioProgram('grey-still')
	text = dp.settingsText(program, 31.0, 'grey-still')
	scenario, hour, back = dp.parseSettings(text)
	assert scenario == 'grey-still' and hour == 31.0
	assert [stage['from'] for stage in back] == [18.0, 30.0]
	assert back[1]['low'] == 40.0 and back[0]['low'] == 0.0
	default_text = dp.settingsText(dp.normalizeProgram(dp.DEFAULTS['stages']), dp.DEFAULTS['hour'], dp.DEFAULTS['scenario'])
	scenario, hour, back = dp.parseSettings(default_text)
	assert scenario == dp.DEFAULTS['scenario'] and hour == dp.DEFAULTS['hour']
	with pytest.raises(ValueError):
		dp.parseSettings('just some words')


def test_readout_has_the_levity_dew_log_fields():
	result = dp.evaluate(dp.scenarioProgram('clear-calm'), 29.5)
	text = dp.readoutText(result)
	for field in ('air=', 'dewPoint=', 'cloudLow=', 'wind=', 'shortwave=', 'surface', 'frostPoint=', 'verdict=',
	              'mode=', 'deposit=', 'cap=', 'water=', 'ice=', 'stage=', 'glass', 'why'):
		assert field in text, field


def test_the_look_uses_a_dense_mist_and_a_full_frost_grain():
	folder = dp.QML_DIR
	assert (folder / 'textures' / 'ice_grain.png').is_file()
	ice = (folder / 'shaders' / 'ice.frag').read_text()
	assert 'sampler2D grainMap' in ice and 'float fill' in ice
	beads = (folder / 'shaders' / 'dew_beads.frag').read_text()
	assert 'layer(w, p, 2.6 * rs' in beads            # the microscopic mist is baked into the bead field
	assert 'layer(w, p, 40.0 * rs' in beads           # with a few coalesced large drops on top
	effect = (folder / 'GlassEffect.qml').read_text()
	assert 'textures/ice_grain.png' in effect and 'property variant grainMap' in effect


def test_the_playground_qml_loads_without_warnings():
	from PySide6.QtCore import QUrl
	from PySide6.QtQuick import QQuickView
	from PySide6.QtWidgets import QApplication
	app = QApplication.instance() or QApplication([])
	view = QQuickView()
	warnings = []
	view.engine().warnings.connect(lambda found: warnings.extend(w.toString() for w in found))
	view.setSource(QUrl.fromLocalFile(str(dp.QML_DIR / 'dew_playground.qml')))
	assert view.status() == QQuickView.Status.Ready, [e.toString() for e in view.errors()]
	assert not view.errors() and not warnings
	root = view.rootObject()
	for name in ('nightSource', 'daySource', 'dayAmount', 'skyColor', 'dew', 'dewFreeze', 'dewSun', 'ice', 'iceSun', 'rain',
	             'clock', 'note', 'title'):
		assert root.property(name) is not None, name
	view.deleteLater()
	app.processEvents()
