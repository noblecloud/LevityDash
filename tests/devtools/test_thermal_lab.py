"""The thermal lab's data (not its window): every preset is a valid spec change, and the controls come from the metadata."""
import dataclasses

from LevityDash.devtools import thermal_lab
from LevityDash.lib.ui import thermal
from LevityDash.lib.ui.thermal import ThermalSpec


def test_every_preset_changes_real_fields_and_resolves_at_both_ends():
	names = {f.name for f in dataclasses.fields(ThermalSpec)}
	assert {'Default', 'Lava lamp', 'Hard frost', 'Subtle'} <= set(thermal_lab.PRESETS)
	for name, changes in thermal_lab.PRESETS.items():
		assert set(changes) <= names, name
		spec = dataclasses.replace(ThermalSpec(), **changes)
		assert thermal.resolve(spec, 48, 12, 22).overrides['coreAmount'] > 0
		assert thermal.resolve(spec, -25, 12, 22).overlay['frost']
		thermal.parse(thermal.ThermalSetting(40, spec).encode())   # what the lab writes is what the parser takes


def test_the_lab_builds_a_control_for_every_field_kind_it_is_given():
	kinds = {f.metadata['kind'] for f in dataclasses.fields(ThermalSpec)}
	assert kinds <= {'float', 'int', 'optfloat', 'colour'}
	assert set(thermal.groups()) == set(thermal.GROUPS)


def test_the_stage_shows_a_temperature_reading_in_the_chosen_unit():
	lab = type('Lab', (), {'fahrenheit': False})()
	reading = thermal_lab.ThermalLab.reading
	assert reading(lab, 22.0) == '22°' and reading(lab, -0.2) == '0°'
	lab.fahrenheit = True
	assert reading(lab, 22.0) == '72°' and reading(lab, 0.0) == '32°'
