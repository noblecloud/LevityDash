"""`preset: sentence`: a built preset of `text` clauses chosen by a `switch`."""
import pytest

from LevityDash.lib import presets, sentence

RULES = [
	{'when': 'rain.now > 0', 'text': 'Raining, easing {rain.stops:in}', 'short': 'Raining'},
	{'text': 'Dry until {rain.next_start:time}, then rain', 'detail': '{rain.next_start:time}'},
]


def _item(rules=RULES, **props):
	return presets.expand([{'preset': 'sentence', 'props': {'rules': rules, **props}}])[0]


def test_it_is_a_built_preset_made_of_a_switch_of_text_items():
	assert 'sentence' in presets.available()
	item = _item()
	assert item['type'] == 'switch'
	assert [child['type'] for child in item['items']] == ['text', 'text', 'text']
	assert item['items'][0]['text'] == 'Raining'
	assert item['items'][1]['text'] == 'Raining, easing {rain.stops:in}'
	assert 'detail' not in item['items'][1]
	assert item['items'][2]['text'] == 'Dry until {rain.next_start:time}, then rain'
	assert item['items'][2]['detail'] == '{rain.next_start:time}'


def test_the_short_words_are_tied_to_the_box_height_and_the_full_ones_to_the_other_side():
	item = _item(short_below=120)
	short, full, tall = item['items']
	assert short['when'] == {'of': 'parent', 'max-height': 120.0, 'and': 'rain.now > 0'}
	assert full['when'] == {'of': 'parent', 'min-height': 120.0, 'and': 'rain.now > 0'}
	assert short['requires'] == 'Raining, easing {rain.stops:in}'
	assert 'detail' not in short and 'detail' not in full
	assert tall.get('when') is None and tall['detail'] == '{rain.next_start:time}'
	assert item['hold'] == '5s' and item['fade'] == '0.15s'


def test_wrap_and_change_animation_reach_the_labels_and_can_be_turned_off():
	item = _item(rules=[{'text': 'Dry now'}], wrap=None, **{'change-animation': None})
	label = item['items'][0]
	assert 'wrap' not in label and 'change-animation' not in label
	item = _item(rules=[{'text': 'Dry now'}])
	label = item['items'][0]
	assert label['wrap'] == 2 and label['change-animation'] == 'blur'
	assert label['text-scale-type'] == 'fill'


def test_a_rule_with_when_false_is_dropped_and_a_default_needs_no_when():
	item = _item(rules=[{'when': False, 'text': 'Never'}, {'when': 'false', 'text': 'Never'}, {'when': 'true', 'text': 'Always'}])
	assert [child['text'] for child in item['items']] == ['Always']
	assert 'when' not in item['items'][0]


def test_no_rules_hides_the_item():
	item = _item(rules=[])
	assert item == {'type': 'group', 'when': False, 'items': []}


@pytest.mark.parametrize('rule, words', [
	({'when': 'a.b > 0'}, 'rule 1 text'),
	({'text': 'Oops {a.b:wat}'}, 'invalid syntax'),
	({'text': 'Oops {one}'}, 'unknown name'),
	({'text': 'Fine', 'colour': 'red'}, 'unknown setting'),
	({'text': 'Fine', 'when': {'of': 'parent'}}, 'rule 1 when'),
])
def test_a_bad_rule_fails_the_preset_with_a_clear_message(rule, words):
	item = presets.expand([{'preset': 'sentence', 'props': {'rules': [rule]}}])[0]
	assert item['type'] == presets.FAILED
	assert words in item['message']


def test_every_property_has_a_default_a_doc_and_a_demonstrated_rule():
	for name, (_, doc) in sentence.PROPS.items():
		assert doc and isinstance(doc, str), name
	preview = _item(rules=[{'text': 'Dry now', 'detail': '{a.b:unit}'}])
	assert preview['type'] == 'switch'
