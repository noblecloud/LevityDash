"""`preset: countdown`: time until a thing, getting louder as it gets close.

A built preset: an item whose layout and `when:` conditions follow the escalation
steps, so it goes through the same `preset:` / `props:` path as a file preset and
saves back in the short form.

	- preset: countdown
	  geometry: {x: 4%, y: 20%, width: 30%, height: 30%}
	  props:
	    title: Parcel arrives
	    target: parcel.eta                 # a timestamp key; or '2027-01-09T12:00'
	    escalate:
	      - {under: 2d,  color: $text}
	      - {under: 3h,  color: $warn}
	      - {under: 10m, color: $bad, beam: true, sticky: true}
	    done: {text: Now, hold: 5m}        # then hides

The value is the expression `until(<target>)` shown with `format: escalate`, or
`escalate-short` across the room. Each escalation step is its own text item with
a `when:` over the remaining time, so colour, size, weight, `beam` and `sticky`
change at the exact boundary. A passed target shows `done.text` for `done.hold`
and then the whole card hides; a missing target hides it; a stale target key
(`reading_age(target) >= stale-after`) keeps counting with a muted
`(unconfirmed)` note.
"""
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

__all__ = ['build', 'PROPS', 'NAME', 'DEFAULT_ESCALATE']

NAME = 'countdown'

DEFAULT_ESCALATE: List[dict] = [
	{'under': '2d', 'color': '$text'},
	{'under': '3h', 'color': '$warn'},
	{'under': '10m', 'color': '$bad', 'size': '92%', 'beam': True, 'sticky': True},
]

#: property name -> (default, doc). The order is the order of the Studio's property list.
PROPS: Dict[str, tuple] = {
	'target': ('environment.light.sunset', 'A timestamp key, a fixed ISO time such as \'2027-01-09T12:00\', or next(Fri 18:00)'),
	'title': (None, 'The card title; null for no header'),
	'escalate': (DEFAULT_ESCALATE, 'The steps, each {under, color, size, weight, beam, sticky}: the smallest `under` above the time left wins; `beam` and `sticky` switch on for that step'),
	'done': ({'text': 'Now', 'hold': '5m'}, 'What shows when the target has passed: {text, hold}; it hides after `hold`; null hides at once'),
	'stale-after': ('15m', 'A target key with no reading for this long is marked unconfirmed; null leaves the mark out'),
	'stale-text': ('(unconfirmed)', 'The muted note beside a stale target'),
	'size': ('close', 'close (value, target clock time and unconfirmed note) or room (one unit, big)'),
	'padding': ('$space_3', 'Padding between the card edge and its content'),
	'spacing': ('$space_1', 'Space between the title and the value'),
	'titleHeight': ('0.55cm', 'Height of the card header title'),
	'titleColor': ('$muted', 'Colour of the card title'),
	'titleFont': ('$display', 'Font of the card title'),
	'color': ('$text', 'Colour of the value before any escalation step changes it'),
	'font': ('$display', 'Font of the value'),
	'weight': ('Bold', 'Weight of the value; a step may change it'),
	'valueHeight': (None, 'Text height of the value; unset is 80% close and 86% room'),
	'change-animation': ('roll', 'Change animation of the digits, such as roll or flip; null for none'),
	'clockColor': ('$muted', 'Colour of the target clock time and the stale note'),
	'clockFont': ('$body', 'Font of the target clock time and the stale note'),
	'clockFormat': ('%-I:%M %p', 'strftime format of the target clock time, in lower case: %-I:%M %p is 4:30 pm'),
	'clockSize': ('64%', 'Text height of the clock line, as a share of its line'),
	'doneColor': ('$muted', 'Colour of the done text'),
	'doneFont': ('$display', 'Font of the done text'),
	'doneHeight': ('64%', 'Text height of the done text, as a share of the card body'),
}

_SIZE = ('close', 'room')
_STEP_KEYS = frozenset({'under', 'color', 'size', 'weight', 'beam', 'sticky'})
_KEY = re.compile(r'^(?:[\w-]+:)?[\w-]+(?:\.[\w-]+)+(?:#\w+)?(?:@[\w.]+)?$')
_DURATION = re.compile(r'^\s*(\d+(?:\.\d+)?)\s*(ms|s|m|h|d|w)?\s*$')
_SECONDS = {'ms': 0.001, 's': 1.0, 'm': 60.0, 'h': 3600.0, 'd': 86400.0, 'w': 604800.0}
_NEXT = re.compile(r'^next\s*\(', re.IGNORECASE)


def _one_of(value: Any, what: str, choices: tuple) -> str:
	if not isinstance(value, str) or value not in choices:
		raise ValueError(f'{what} is {value!r}; it is {" or ".join(choices)}')
	return value


def _duration(value: Any, what: str) -> tuple:
	"""``(seconds, text)`` of a duration such as ``2d`` or ``5m``; a bare number is seconds."""
	if isinstance(value, (int, float)) and not isinstance(value, bool):
		value = f'{value:g}s'
	if not isinstance(value, str) or (match := _DURATION.match(value)) is None:
		raise ValueError(f'{what} is {value!r}; write a duration such as 2d, 3h or 10m')
	seconds = float(match.group(1)) * _SECONDS[match.group(2) or 's']
	if seconds <= 0:
		raise ValueError(f'{what} is {value!r}; it must be more than zero')
	return seconds, value.strip()


def _target(target: Any, clock_format: str = '%-I:%M %p') -> tuple:
	"""``(expression argument, key or None, clock text or None)`` for the target property."""
	if target is None:
		return None, None, None
	if hasattr(target, 'year') and hasattr(target, 'strftime'):
		text = target.isoformat(timespec='seconds')
		return repr(text), None, target.strftime(clock_format).lower()
	if not isinstance(target, str) or not target.strip():
		raise ValueError(f'target is {target!r}; write a timestamp key, an ISO time, or next(Fri 18:00)')
	text = target.strip()
	if _NEXT.match(text):
		inner = text[text.index('(') + 1:].rstrip().removesuffix(')').strip().strip('"\'')
		return text, None, inner or None
	try:
		instant = datetime.fromisoformat(text)
	except ValueError:
		if _KEY.match(text):
			return text, text, None
		raise ValueError(f'target is {target!r}; write a timestamp key, an ISO time such as \'2027-01-09T12:00\', or next(Fri 18:00)') from None
	return repr(text), None, instant.strftime(clock_format).lower()


def _steps(raw: Any) -> List[dict]:
	if raw is None:
		return []
	if not isinstance(raw, list):
		raise ValueError(f'escalate is {raw!r}; it is a list of steps {{under, color, size, weight, beam, sticky}}')
	if not raw:
		return []
	steps: List[dict] = []
	thresholds: Dict[float, str] = {}
	for n, step in enumerate(raw, start=1):
		if not isinstance(step, dict):
			raise ValueError(f'escalation step {n} is {step!r}; it is a mapping')
		unknown = set(step) - _STEP_KEYS
		if unknown:
			raise ValueError(f'escalation step {n} has unknown setting{"s" if len(unknown) > 1 else ""} {", ".join(sorted(unknown))}; it takes under, color, size, weight, beam, sticky')
		if 'under' not in step:
			raise ValueError(f'escalation step {n} has no under; write the time it starts at, such as under: 3h')
		seconds, text = _duration(step['under'], f'escalate step {n} under')
		if seconds in thresholds:
			raise ValueError(f'escalation step {n} repeats under {text}')
		thresholds[seconds] = text
		beam = step.get('beam')
		if beam is not None and not isinstance(beam, (bool, dict)):
			raise ValueError(f'escalation step {n} beam is {beam!r}; write true or a beam: mapping')
		sticky = step.get('sticky')
		if sticky is not None and not isinstance(sticky, bool):
			raise ValueError(f'escalation step {n} sticky is {sticky!r}; write true or false')
		steps.append({**step, 'under': text, '_seconds': seconds})
	steps.sort(key=lambda s: s['_seconds'])
	previous = None
	for n, step in enumerate(steps):
		step['_previous'] = previous
		previous = step['under']
	return steps


def _stepCondition(target_expr: str, step: dict) -> str:
	condition = f'until({target_expr}) > 0 and until({target_expr}) < {step["under"]}'
	if step['_previous'] is not None:
		condition += f' and until({target_expr}) >= {step["_previous"]}'
	return condition


def _valueItem(props: Dict[str, Any], size: str, target_expr: str, fmt: str, box: dict, *,
		color: str, height: Any, weight: str, when: Optional[str] = None) -> dict:
	label: Dict[str, Any] = {
		'alignment': 'CenterLeft' if size == 'close' else 'Center',
		'color': color,
		'font': props['font'],
		'weight': weight,
	}
	if height is not None:
		label['text-height'] = str(height)
	if props['change-animation'] is not None:
		label['change-animation'] = props['change-animation']
	item: Dict[str, Any] = {
		'type': 'realtime.text', 'key': f'until({target_expr})', 'title': False, 'geometry': dict(box),
		'display': {'unitPosition': 'Hidden', 'format': fmt, 'valueLabel': label},
	}
	if when is not None:
		item['when'] = when
	return item


def _footer(props: Dict[str, Any], target_key: Optional[str], clock: Optional[str], stale_condition: Optional[str],
		box: dict) -> Optional[dict]:
	"""The close-up line under the value: ``at 4:30 pm`` and the muted stale note."""
	items: List[dict] = []
	if target_key is not None:
		items.append({
			'type': 'text', 'text': 'at', 'color': props['clockColor'], 'font': props['clockFont'],
			'alignment': 'CenterLeft', 'text-height': props['clockSize'],
			'geometry': {'x': '0%', 'y': '0%', 'width': '7%', 'height': '100%'},
		})
		items.append({
			'type': 'realtime.text', 'key': target_key, 'title': False,
			'geometry': {'x': '7%', 'y': '0%', 'width': '40%', 'height': '100%'},
			'display': {
				'unitPosition': 'Hidden', 'format': props['clockFormat'],
				'valueLabel': {'alignment': 'CenterLeft', 'color': props['clockColor'], 'font': props['clockFont'],
					'text-height': props['clockSize']},
			},
		})
	elif clock is not None:
		items.append({
			'type': 'text', 'text': f'at {clock}', 'color': props['clockColor'], 'font': props['clockFont'],
			'alignment': 'CenterLeft', 'text-height': props['clockSize'],
			'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		})
	if stale_condition is not None:
		x = 47 if (target_key is not None or clock is not None) else 0
		items.append({
			'type': 'text', 'text': props['stale-text'], 'color': props['clockColor'], 'font': props['clockFont'],
			'alignment': 'CenterLeft', 'text-height': props['clockSize'], 'when': stale_condition,
			'geometry': {'x': f'{x}%', 'y': '0%', 'width': f'{100 - x}%', 'height': '100%'},
		})
	if not items:
		return None
	return {'type': 'group', 'geometry': dict(box), 'items': items}


def build(props: Dict[str, Any]) -> dict:
	size = _one_of(props['size'], 'size', _SIZE)
	clock_format = props['clockFormat']
	if not isinstance(clock_format, str) or not clock_format:
		raise ValueError(f'clockFormat is {clock_format!r}; write a strftime format such as %-I:%M %p')
	target_expr, target_key, target_clock = _target(props['target'], clock_format)
	if target_expr is None:
		return {'type': 'group', 'when': False, 'items': []}
	steps = _steps(props['escalate'])
	stale_after = props['stale-after']
	stale_condition = None
	if stale_after is not None and stale_after is not False:
		_, stale_text = _duration(stale_after, 'stale-after')
		if target_key is not None:
			stale_condition = f'reading_age({target_key}) >= {stale_text}'

	done = props['done']
	done_text = None
	done_hold = None
	if done is not None and done is not False:
		if not isinstance(done, dict):
			raise ValueError(f'done is {done!r}; write {{text: Now, hold: 5m}} or null')
		unknown = set(done) - {'text', 'hold'}
		if unknown:
			raise ValueError(f'done has unknown setting{"s" if len(unknown) > 1 else ""} {", ".join(sorted(unknown))}; it takes text and hold')
		done_text = done.get('text', 'Now')
		if not isinstance(done_text, str) or not done_text.strip():
			raise ValueError(f'done text is {done_text!r}; write some words or null for done')
		hold = done.get('hold', '5m')
		if hold not in (None, False, 0):
			_, done_hold = _duration(hold, 'done hold')

	until = f'until({target_expr})'
	since = f'since({target_expr})'
	if target_clock is None:
		# A next(...) rule: show the rule's own text, or nothing, as the clock line.
		target_clock = None

	if done_hold and done_text is not None:
		show = f'{until} > 0 or ({until} <= 0 and {since} < {done_hold})'
	else:
		show = f'{until} > 0'

	# -- escalating value items --
	fmt = 'escalate-short' if size == 'room' else 'escalate'
	value_box = {'x': '0%', 'y': '0%', 'width': '100%', 'height': '88%' if size == 'room' else '64%'}
	default_height = props['valueHeight']
	if default_height is None:
		default_height = '86%' if size == 'room' else '80%'
	values: List[dict] = []
	base_condition = None
	if steps:
		base_condition = f'{until} > 0 and {until} >= {steps[-1]["under"]}'
	values.append(_valueItem(props, size, target_expr, fmt, value_box,
		color=props['color'], height=default_height, weight=props['weight'], when=base_condition))
	beam_conditions: List[str] = []
	sticky_conditions: List[str] = []
	beam_settings: dict = {}
	for step in steps:
		condition = _stepCondition(target_expr, step)
		height = step.get('size', default_height)
		values.append(_valueItem(props, size, target_expr, fmt, value_box,
			color=step.get('color') or props['color'], height=height,
			weight=step.get('weight') or props['weight'], when=condition))
		beam = step.get('beam')
		if beam:
			beam_conditions.append(condition)
			if isinstance(beam, dict):
				beam_settings.update(beam)
		if step.get('sticky'):
			sticky_conditions.append(condition)

	counting: Dict[str, Any] = {'type': 'group', 'items': list(values)}
	if size == 'close':
		footer = _footer(props, target_key, target_clock, stale_condition,
			{'x': '0%', 'y': '66%', 'width': '100%', 'height': '22%'})
		if footer is not None:
			counting['items'].append(footer)
	else:
		if stale_condition is not None:
			counting['items'].append({
				'type': 'text', 'text': props['stale-text'], 'color': props['clockColor'], 'font': props['clockFont'],
				'alignment': 'Center', 'text-height': '48%', 'when': stale_condition,
				'geometry': {'x': '0%', 'y': '88%', 'width': '100%', 'height': '12%'},
			})

	if done_text is not None:
		finished = {'type': 'group', 'when': f'{until} <= 0', 'items': [{
			'type': 'text', 'text': done_text, 'color': props['doneColor'], 'font': props['doneFont'],
			'alignment': 'CenterLeft' if size == 'close' else 'Center', 'text-height': props['doneHeight'],
			'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		}]}
	else:
		finished = {'type': 'group', 'when': False, 'items': []}

	body: Dict[str, Any] = {'type': 'switch', 'items': [{'when': f'{until} > 0', **counting}, finished,
		{'type': 'group', 'items': []}], 'flex': {'grow': 1}}
	title = props['title']
	if title is not None:
		if not isinstance(title, str):
			raise ValueError(f'title is {title!r}; write text or null')
		header = {'type': 'text', 'text': title, 'size': props['titleHeight'], 'color': props['titleColor'],
			'font': props['titleFont'], 'alignment': 'CenterLeft'}
		root: Dict[str, Any] = {'type': 'stack', 'direction': 'Vertical', 'spacing': props['spacing'],
			'padding': props['padding'], 'items': [header, body]}
	else:
		root = {'type': 'stack', 'direction': 'Vertical', 'spacing': 0, 'padding': props['padding'], 'items': [body]}
	root['when'] = show
	if beam_conditions:
		beam = dict(beam_settings)
		beam['active'] = ' or '.join(f'({c})' for c in beam_conditions)
		root['beam'] = beam
	if sticky_conditions:
		root['sticky'] = ' or '.join(f'({c})' for c in sticky_conditions)
	return root
