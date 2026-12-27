"""`pick(data, path)`: one value out of a parsed JSON answer, by a short path. Qt-free, no LevityDash imports.

	name                  a field
	data.items[0].temp    fields and list places; [-1] is the last one
	disks[name=root].used the first item of a list whose field is this
	["odd.name"].value    a field whose name has a dot, a space or a bracket in it
	items[#]              how many there are
	                      an empty path is the whole answer

A leading `$` or `$.` is taken too, as other tools write it.
"""
import re
from functools import lru_cache
from typing import Any, Callable, Tuple

__all__ = ['Missing', 'parsePath', 'pick']

_STEP = re.compile(r'''
	\[\s*(?P<count>\#)\s*\]
	| \[\s*(?P<place>-?\d+)\s*\]
	| \[\s*(?P<quote>["'])(?P<quoted>.*?)(?P=quote)\s*\]
	| \[\s*(?P<field>[^\[\]="']+?)\s*=\s*(?P<wanted>"[^"]*"|'[^']*'|[^\[\]]*?)\s*\]
	| (?P<name>[^.\[\]]+)
''', re.VERBOSE)


class Missing(LookupError):
	"""The answer has nothing at this path."""


def _text(value: Any) -> str:
	"""A JSON value as it is written in a path: `true`, not `True`."""
	if isinstance(value, bool):
		return 'true' if value else 'false'
	return 'null' if value is None else str(value)


def _named(name: str) -> Callable[[Any], Any]:
	def step(data: Any) -> Any:
		if isinstance(data, dict) and name in data:
			return data[name]
		if isinstance(data, list) and re.fullmatch(r'-?\d+', name):
			return _placed(int(name))(data)
		raise Missing(name)
	return step


def _placed(place: int) -> Callable[[Any], Any]:
	def step(data: Any) -> Any:
		if isinstance(data, list) and -len(data) <= place < len(data):
			return data[place]
		raise Missing(f'[{place}]')
	return step


def _matching(field: str, wanted: str) -> Callable[[Any], Any]:
	inner = parsePath(field)

	def step(data: Any) -> Any:
		for item in data if isinstance(data, list) else ():
			try:
				if _text(_walk(item, inner)) == wanted:
					return item
			except Missing:
				continue
		raise Missing(f'[{field}={wanted}]')
	return step


def _count(data: Any) -> int:
	if isinstance(data, (list, dict)):
		return len(data)
	raise Missing('[#]')


@lru_cache(maxsize=512)
def parsePath(path: str) -> Tuple[Callable[[Any], Any], ...]:
	"""The steps of `path`. Raises ValueError when it cannot be read."""
	text = path.strip()
	if text.startswith('$'):
		text = text[1:].removeprefix('.')
	steps, at = [], 0
	while at < len(text):
		if steps and text[at] == '.':
			at += 1
			if at < len(text) and text[at] == '[':
				raise ValueError(f'{path!r}: a dot before a bracket at {at}')
		found = _STEP.match(text, at)
		if found is None:
			raise ValueError(f'{path!r} cannot be read from {text[at:] or "its end"!r} on')
		if steps and found['name'] is not None and text[at - 1] != '.':
			raise ValueError(f'{path!r}: a dot is missing before {found["name"]!r}')
		if found['count']:
			steps.append(_count)
		elif found['place'] is not None:
			steps.append(_placed(int(found['place'])))
		elif found['quote']:
			steps.append(_named(found['quoted']))
		elif found['field'] is not None:
			wanted = found['wanted']
			steps.append(_matching(found['field'], wanted[1:-1] if wanted[:1] in ('"', "'") else wanted))
		else:
			steps.append(_named(found['name'].strip()))
		at = found.end()
	return tuple(steps)


def _walk(data: Any, steps: Tuple[Callable[[Any], Any], ...]) -> Any:
	for step in steps:
		data = step(data)
	return data


def pick(data: Any, path: str) -> Any:
	"""What `data` has at `path`. Raises `Missing` when there is nothing there, ValueError when the path is wrong."""
	return _walk(data, parsePath(path))
