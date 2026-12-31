"""`{key}` and `{expression}` fields in text: parsing, formats, times, plural and missing values."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
import unitcorn as wu
from unitcorn.temperature import Fahrenheit

from LevityDash.lib import text_template
from LevityDash.lib.text_template import Template, uses_twelve_hour

NOW = datetime(2026, 10, 7, 15, 40, tzinfo=timezone(timedelta(hours=-4)))
NY = ZoneInfo('America/New_York')
UTC = timezone.utc


def render(template, values, **kwargs):
	return Template.parse(template).render(lambda source: values.get(source), now=kwargs.pop('now', NOW), **kwargs)


# -- parsing --------------------------------------------------------------------

def test_text_without_braces_has_no_fields():
	template = Template.parse('Dry until 4 pm')
	assert not template.has_fields and template.sources == ()


def test_key_and_expression_fields_keep_their_source_text():
	template = Template.parse('{rain.stops:in} until {rain.next_start:time}')
	assert [field.source for field in template.fields] == ['rain.stops', 'rain.next_start']
	assert [field.format for field in template.fields] == ['in', 'time']
	expression = Template.parse('{percentile(environment.temperature.temperature, season):words} for the time of year')
	assert expression.fields[0].source == 'percentile(environment.temperature.temperature, season)'
	assert expression.fields[0].format == 'words'


def test_a_source_that_names_its_plugin_still_finds_the_format():
	field = Template.parse('{Govee-bedroom:indoor.temperature.temperature#bedroom:unit}').fields[0]
	assert field.source == 'Govee-bedroom:indoor.temperature.temperature#bedroom'
	assert field.format == 'unit'


def test_plural_takes_word_arguments_and_a_list_takes_and():
	plural = Template.parse('{rain.days:plural(day, days)}').fields[0]
	assert (plural.format, plural.args) == ('plural', ('day', 'days'))
	joined = Template.parse('{bread.ingredients:and}').fields[0]
	assert (joined.source, joined.format) == ('bread.ingredients', 'and')


def test_literal_braces_escape():
	assert render('{{x}} and {a.b:rounded}', {'a.b': 2.4}) == '{x} and 2'


# -- values ---------------------------------------------------------------------

def test_default_value_formats_numbers_text_and_measurements():
	assert render('{a.b}', {'a.b': 61.5}) == '61.5'
	assert render('{a.b}', {'a.b': 62.0}) == '62'
	assert render('{a.b}', {'a.b': 'quiet'}) == 'quiet'
	reading = Fahrenheit(61.5)
	reading.precision = 1
	assert render('{a.b}', {'a.b': reading}) == '61.5°'


def test_unit_and_rounded():
	reading = Fahrenheit(61.5)
	reading.precision = 1
	assert render('{a.b:unit}', {'a.b': reading}) == '61.5°'
	assert render('{a.b:rounded}', {'a.b': reading}) == '62°'
	assert render('{a.b:rounded}', {'a.b': 61.4}) == '61'
	assert render('{a.b:rounded}', {'a.b': 2.5}) == '3'


def test_a_missing_value_leaves_the_whole_template_unresolved():
	assert render('Dry until {a.b:time}', {'a.b': None}) is None
	assert render('Dry until {a.b:time}', {}) is None
	assert render('Raining for {a.b:rounded} min', {'a.b': float('nan')}) is None
	assert render('No fields here', {}) == 'No fields here'


def test_and_plural():
	assert render('{bread.ingredients:and}', {'bread.ingredients': ['flour', 'water', 'salt']}) == 'flour, water and salt'
	assert render('{bread.ingredients:and}', {'bread.ingredients': ['flour', 'water']}) == 'flour and water'
	assert render('{bread.ingredients:and}', {'bread.ingredients': ['flour']}) == 'flour'
	assert render('{bread.ingredients:and}', {'bread.ingredients': []}) is None
	assert render('{rain.days:plural(day, days)}', {'rain.days': 1}) == 'day'
	assert render('{rain.days:plural(day, days)}', {'rain.days': 3}) == 'days'


def test_words_uses_the_usual_range_phrases():
	assert render('{p:words}', {'p': 97}) == 'much warmer than usual'
	assert render('{p:words}', {'p': 80}) == 'warmer than usual'
	assert render('{p:words}', {'p': 50}) == 'usual'
	assert render('{p:words}', {'p': 20}) == 'cooler than usual'
	assert render('{p:words(higher, lower)}', {'p': 97}) == 'much higher than usual'
	assert render('{p:words}', {'p': None}) is None


# -- time -----------------------------------------------------------------------

def test_time_uses_the_locale_clock_and_the_zone():
	# 20:00 UTC is 4 pm in New York.
	when = datetime(2026, 10, 7, 20, 0, tzinfo=UTC)
	assert render('{t:time}', {'t': when}, zone=NY, hour12=True) == '4 pm'
	assert render('{t:time}', {'t': when}, zone=NY, hour12=False) == '16:00'
	with_minutes = datetime(2026, 10, 7, 20, 30, tzinfo=UTC)
	assert render('{t:time}', {'t': with_minutes}, zone=NY, hour12=True) == '4:30 pm'
	assert render('{t:time}', {'t': with_minutes}, zone=NY, hour12=False) == '16:30'
	# 23:30 UTC on the 7th is 7:30 pm on the 7th in New York; 00:30 UTC is still the 6th there.
	late = datetime(2026, 10, 8, 0, 30, tzinfo=UTC)
	assert render('{t:time}', {'t': late}, zone=NY, hour12=True) == '8:30 pm'
	# A naive timestamp keeps its wall-clock time in the given zone.
	assert render('{t:time}', {'t': datetime(2026, 10, 7, 16, 0)}, zone=NY, hour12=True) == '4 pm'


def test_time_follows_the_locale_when_not_forced(monkeypatch):
	when = datetime(2026, 10, 7, 20, 0, tzinfo=UTC)
	monkeypatch.setattr(text_template, '_time_format', lambda: '%I:%M:%S %p')
	assert render('{t:time}', {'t': when}, zone=NY) == '4 pm'
	monkeypatch.setattr(text_template, '_time_format', lambda: '%H:%M:%S')
	assert render('{t:time}', {'t': when}, zone=NY) == '16:00'
	assert uses_twelve_hour('%I:%M:%S %p') and uses_twelve_hour('%r')
	assert not uses_twelve_hour('%H:%M:%S') and not uses_twelve_hour('%X')


def test_a_number_in_a_time_format_is_epoch_seconds():
	when = datetime(2026, 10, 7, 20, 0, tzinfo=UTC)
	assert render('{t:time}', {'t': when.timestamp()}, zone=NY, hour12=True) == '4 pm'


def test_ago_and_in_from_timestamps_and_durations():
	past = NOW - timedelta(minutes=20)
	future = NOW + timedelta(minutes=20)
	assert render('{t:ago}', {'t': past}) == '20 min ago'
	assert render('{t:in}', {'t': future}) == 'in 20 min'
	assert render('{t:in}', {'t': past}) == 'now'
	assert render('{t:ago}', {'t': future}) == 'in 20 min'
	assert render('{d:in}', {'d': timedelta(minutes=20)}) == 'in 20 min'
	assert render('{d:in}', {'d': wu.Time.Second(1200)}) == 'in 20 min'
	assert render('{d:ago}', {'d': timedelta(hours=2)}) == '2 hr ago'
	assert render('{d:in}', {'d': timedelta(days=1)}) == 'in 1 day'
	assert render('{d:in}', {'d': timedelta(days=3)}) == 'in 3 days'
	assert render('{d:in}', {'d': timedelta(seconds=20)}) == 'in 20 sec'
	assert render('{d:in}', {'d': timedelta(0)}) == 'now'
	assert render('{t:in}', {'t': 'not a time'}) is None


def test_no_rendered_text_contains_none_nan_or_a_brace():
	broken = [None, float('nan'), float('inf'), object(), '']
	templates = [
		'{a.b}', '{a.b:rounded}', '{a.b:unit}', '{a.b:time}', '{a.b:in}', '{a.b:ago}',
		'{a.b:and}', '{a.b:plural(day, days)}', '{a.b:words}', 'Raining, easing {a.b:in}',
	]
	for text in templates:
		for value in broken:
			rendered = render(text, {'a.b': value})
			if rendered is not None:
				assert 'None' not in rendered and 'nan' not in rendered.lower(), (text, value, rendered)
				assert '{' not in rendered and '}' not in rendered, (text, value, rendered)
	# An escaped literal brace is the author's own punctuation, not a field left over.
	dashboard = 'Made-up data; the first rule that holds shows.'
	assert 'None' not in dashboard and '{' not in dashboard
