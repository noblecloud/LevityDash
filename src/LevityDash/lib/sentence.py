"""`preset: sentence`: one line of plain language, chosen by rules.

A built preset: a `switch` whose children are `text` items, one per rule, so it
goes through the same `preset:` / `props:` path as a file preset and saves back
in the short form.

	- preset: sentence
	  geometry: {x: 4%, y: 4%, width: 92%, height: 10%}
	  props:
	    rules:
	      - when: 'rain.now > 0'
	        text: 'Raining, easing {rain.stops:in}'
	      - when: 'until(rain.next_start) < 6h'
	        text: 'Dry until {rain.next_start:time}, then rain'
	      - text: '{percentile(environment.temperature.temperature, season):words} for the time of year'

The first rule whose `when:` holds is shown; one with no `when:` (or `when: true`)
is the default. A rule whose text field has no value is skipped and the next
rule is tried. Each rule may carry a `short:` text used while the box is under
`short_below` pixels tall (across the room) and a `detail:` second muted line
for the numbers behind the words (up close). A reading older than `stale_after`
adds the muted `stale_note` instead of stating the old value as current.
"""
from typing import Any, Dict, List, Optional

from LevityDash.lib.plugins.expressions import Expression, ExpressionError
from LevityDash.lib.text_template import Template

__all__ = ['build', 'PROPS', 'NAME']

NAME = 'sentence'

#: property name -> (default, doc). The order is the order of the Studio's property list.
PROPS: Dict[str, tuple] = {
	'rules': ([], 'The clauses: a list of {when, text, short, detail}; the first whose when holds shows; a clause with no when is the default'),
	'short_below': (140, 'Box height in pixels under which a rule\'s `short` words are used, when it has them'),
	'stale_after': ('1h', 'A reading older than this marks the shown clause stale; null turns the check off'),
	'stale_note': ('(as of {time})', 'The muted note added to a stale clause; {time} is the reading\'s clock time'),
	'font': ('$display', 'Font of the sentence'),
	'weight': ('Medium', 'Weight of the sentence'),
	'color': ('$text', 'Colour of the sentence'),
	'alignment': ('CenterLeft', 'Alignment of the sentence in its box'),
	'hold': ('5s', 'Seconds a chosen clause must stay true before the switch flips'),
	'fade': ('0.15s', 'Seconds the old clause fades out and the new one in'),
	'wrap': (2, 'Long clauses shrink to a floor, then wrap to this many lines, then elide; null keeps one line'),
	'change-animation': ('blur', 'Change animation of the words when a field updates; null for none'),
}

_RULE_KEYS = frozenset({'when', 'text', 'short', 'detail'})


def _check_template(text: Any, what: str) -> str:
	"""Validate a rule's words: plain text, or a template whose every field is a key or expression."""
	if not isinstance(text, str) or not text.strip():
		raise ValueError(f'{what} is {text!r}; write some words')
	if '{' not in text:
		return text
	template = Template.parse(text)
	if not template.has_fields:
		return text
	for field in template.fields:
		try:
			Expression.parse(field.source)
		except ExpressionError as error:
			raise ValueError(f'{what} {text!r}: {error}') from error
	return text


def _rule(raw: Any, index: int, props: Dict[str, Any]) -> Dict[str, Any]:
	"One rule as its label settings, or None-skips for when: false."
	number = index + 1
	if not isinstance(raw, dict):
		raise ValueError(f'rule {number} is {raw!r}; write {{when, text, short, detail}}')
	unknown = set(raw) - _RULE_KEYS
	if unknown:
		raise ValueError(f'rule {number} has unknown setting{"s" if len(unknown) > 1 else ""} {", ".join(sorted(unknown))}; it takes when, text, short and detail')
	text = _check_template(raw.get('text'), f'rule {number} text')
	short = raw.get('short')
	if short is not None:
		short = _check_template(short, f'rule {number} short')
	detail = raw.get('detail')
	if detail is not None:
		detail = _check_template(detail, f'rule {number} detail')

	when = raw.get('when', None)
	if when is False:
		return {'when': False}
	if when is not None and not isinstance(when, (str, bool)):
		raise ValueError(f'rule {number} when is {when!r}; write an expression, true or leave it out')
	if isinstance(when, str) and not when.strip():
		when = None
	if when is True:
		when = None
	if isinstance(when, str):
		lowered = when.strip().lower()
		if lowered == 'true':
			when = None
		elif lowered == 'false':
			return {'when': False}
	return {'when': when, 'text': text, 'short': short, 'detail': detail}


def _label(props: Dict[str, Any], text: str, detail: Optional[str], when: Any, requires: Optional[str] = None) -> Dict[str, Any]:
	item: Dict[str, Any] = {
		'type': 'text',
		'text': text,
		'font': props['font'],
		'weight': props['weight'],
		'color': props['color'],
		'alignment': props['alignment'],
		'text-scale-type': 'fill',
		'stale-after': props['stale_after'],
		'stale-note': props['stale_note'],
	}
	if detail is not None:
		item['detail'] = detail
	if requires is not None:
		item['requires'] = requires
	if props.get('wrap') is not None:
		item['wrap'] = props['wrap']
	if props['change-animation'] is not None:
		item['change-animation'] = props['change-animation']
	if when is not None:
		item['when'] = when
	return item


def _size_and(below: bool, height: float, when: Optional[str]):
	"""A parent-height condition, combined with the rule's when (if it has one)."""
	key = 'max-height' if below else 'min-height'
	spec: Dict[str, Any] = {'of': 'parent', key: float(height)}
	if when is not None:
		spec['and'] = when
	return spec


def build(props: Dict[str, Any]) -> dict:
	rules = props['rules']
	if rules is None:
		rules = []
	if not isinstance(rules, list):
		raise ValueError(f'rules is {rules!r}; write a list of {{when, text, short, detail}}')
	threshold = props['short_below']
	if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
		raise ValueError(f'short_below is {threshold!r}; write a height in pixels such as 140')
	threshold = float(threshold)
	parsed = [_rule(raw, index, props) for index, raw in enumerate(rules)]
	if any(rule.get('when') is False for rule in parsed):
		parsed = [rule for rule in parsed if rule.get('when') is not False]

	items: List[dict] = []
	for rule in parsed:
		when, text, short, detail = rule['when'], rule['text'], rule.get('short'), rule.get('detail')
		if short is not None and threshold > 0:
			requires = text if Template.parse(text).has_fields else None
			items.append(_label(props, short, None, _size_and(True, threshold, when), requires))
			items.append(_label(props, text, detail, _size_and(False, threshold, when)))
		else:
			items.append(_label(props, text, detail, when))

	if not items:
		return {'type': 'group', 'when': False, 'items': []}
	root: Dict[str, Any] = {'type': 'switch', 'items': items}
	if props.get('hold') is not None:
		root['hold'] = props['hold']
	if props.get('fade') is not None:
		root['fade'] = props['fade']
	return root
