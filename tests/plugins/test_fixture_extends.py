"""A scenario can build on another (`extends`, `drop`, `edit`), and the real-week scenarios load."""
import pytest

pytest.importorskip('PySide6')

from LevityDash.lib.plugins.builtin import Fixture as fixture  # noqa: E402


def _write(tmp_path, name, text):
	path = tmp_path / f'{name}.yaml'
	path.write_text(text)
	return str(path)


def test_extends_edits_drops_and_merges(tmp_path):
	_write(tmp_path, 'base', """
name: base
date: '2026-12-22'
keys:
  environment.temperature.temperature: {unit: c, value: 10, series: [1, 2, 3, 4]}
  indoor.temperature.temperature#bedroom: {unit: c, value: 20}
  aircraft.count: {unit: int, value: 3}
""")
	child = _write(tmp_path, 'child', f"""
extends: {tmp_path / 'base.yaml'}
drop: [aircraft.]
keys:
  environment.temperature.temperature: {{offset: 5, edit: [{{hours: [1, 3], set: null}}]}}
""")
	scenario = fixture.loadScenario(child)
	assert scenario['date'] == '2026-12-22'
	assert 'aircraft.count' not in scenario['keys']
	assert 'indoor.temperature.temperature#bedroom' in scenario['keys']
	entry = scenario['keys']['environment.temperature.temperature']
	assert entry['series'] == [6, None, None, 9]
	assert entry['value'] == 15
	assert entry['unit'] == 'c'


def test_edit_scales_a_window(tmp_path):
	_write(tmp_path, 'base', "keys: {a.b: {unit: c, series: [1, 1, 1, 1]}}\n")
	child = _write(tmp_path, 'child', f"extends: {tmp_path / 'base.yaml'}\nkeys: {{a.b: {{edit: [{{hours: [2, 4], scale: 3}}]}}}}\n")
	assert fixture.loadScenario(child)['keys']['a.b']['series'] == [1, 1, 3, 3]


@pytest.mark.parametrize('name', ['live-week', 'live-heat', 'live-storm', 'live-missing'])
def test_real_week_scenarios_load(name):
	scenario = fixture.loadScenario(name)
	assert scenario['keys']
	fixture.buildSchema(scenario)
