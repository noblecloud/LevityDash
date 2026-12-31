"""Word clock rules: a letter grid and a phrase rule set that picks the lit words.

A rule set is a JSON file in `resources/retro/wordclock/<name>.json`:

    {
      "name": "english-five-minute",
      "grid": ["ITLISASTIME", ...],          # optional default grid
      "it": ["IT", "IS"],                     # the words every phrase starts with
      "hours": ["TWELVE", "ONE", ..., "ELEVEN"],   # indexed by hour % 12
      "minutes": {
        "0":  {"before": [], "after": ["OCLOCK"]},
        "5":  {"before": ["FIVE", "PAST"], "after": []},
        "35": {"before": ["TWENTY", "FIVE", "TO"], "hourOffset": 1, "after": []},
        ...
      }
    }

The minutes are in five-minute steps and the time is rounded to the nearest five (ties up). A
phrase is `it + before + hour(hour + hourOffset) + after`. Each word is lit by finding it left to
right on one row of the grid, so the grid text is data: any language or custom puzzle whose rows
hold the rule's words works. Everything here is Qt-free so the phrases can be tested over a day.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Iterable, List, Optional, Sequence, Tuple

from .glyphs import RESOURCES, RetroError

__all__ = [
	'WordclockError', 'RULES_DIR', 'ruleNames', 'loadRule', 'validateRule', 'validateGrid',
	'minuteFive', 'minuteKey', 'phraseWords', 'phrase', 'findWord', 'litCells', 'litIndices',
	'requiredWords',
]

RULES_DIR = RESOURCES / 'wordclock'
_NAME = re.compile(r'^[a-z0-9][a-z0-9_-]*$')


class WordclockError(RetroError):
	"""A word clock rule set or grid the item cannot use."""


def ruleNames() -> List[str]:
	"""The rule sets shipped in `resources/retro/wordclock`."""
	if not RULES_DIR.is_dir():
		return []
	return sorted(p.stem for p in RULES_DIR.glob('*.json') if p.is_file())


@lru_cache(maxsize=16)
def _load(name: str) -> dict:
	if not isinstance(name, str) or not _NAME.match(name.strip()):
		raise WordclockError(f'wordclock phrase is a rule name such as english-five-minute, not {name!r}'
		                     + (f'; it has: {", ".join(ruleNames())}' if ruleNames() else ''))
	key = name.strip()
	path = RULES_DIR / f'{key}.json'
	if not path.is_file():
		have = ruleNames()
		raise WordclockError(f'unknown wordclock phrase {name!r}; known phrases: {", ".join(have) if have else "none"}')
	try:
		data = json.loads(path.read_text())
	except Exception as error:  # noqa: BLE001 - a broken rule file names itself
		raise WordclockError(f'wordclock rule {path.name} could not be read: {error}') from None
	if not isinstance(data, dict):
		raise WordclockError(f'wordclock rule {path.name} is a mapping')
	data.setdefault('name', key)
	return validateRule(data, path.name)


def loadRule(name: Optional[str] = None) -> dict:
	"""A rule set by name (default `english-five-minute`); a cached plain dict."""
	return _load(str(name or 'english-five-minute').strip().lower())


def _words(value, what: str) -> List[str]:
	if not isinstance(value, (list, tuple)) or not value:
		raise WordclockError(f'wordclock rule: {what} is a list of words')
	out = []
	for word in value:
		if not isinstance(word, str) or not word or any(c.isspace() for c in word):
			raise WordclockError(f'wordclock rule: {what} has a bad word {word!r}')
		out.append(word.upper())
	return out


def validateRule(data: dict, where: str = 'rule') -> dict:
	"""Check a rule mapping's shape; returns a normalized copy."""
	grid = data.get('grid')
	if grid is not None:
		if not isinstance(grid, (list, tuple)) or not grid or not all(isinstance(r, str) and r for r in grid):
			raise WordclockError(f'wordclock rule {where}: grid is a list of letter rows')
		width = len(grid[0])
		if any(len(r) != width for r in grid):
			raise WordclockError(f'wordclock rule {where}: grid rows are all the same length')
		grid = [str(r) for r in grid]
	hours = _words(data.get('hours'), 'hours')
	if len(hours) != 12:
		raise WordclockError(f'wordclock rule {where}: hours is twelve hour names, not {len(hours)}')
	it = _words(data.get('it', []), 'it') if data.get('it') else []
	rawMinutes = data.get('minutes')
	if not isinstance(rawMinutes, dict) or not rawMinutes:
		raise WordclockError(f'wordclock rule {where}: minutes is a mapping of minute -> phrase')
	minutes = {}
	for rawKey, entry in rawMinutes.items():
		try:
			minute = int(str(rawKey))
		except ValueError:
			raise WordclockError(f'wordclock rule {where}: minute {rawKey!r} is not a number') from None
		if minute % 5 or not 0 <= minute < 60:
			raise WordclockError(f'wordclock rule {where}: minute {rawKey!r} is not a five-minute step')
		if not isinstance(entry, dict):
			raise WordclockError(f'wordclock rule {where}: minute {rawKey!r} is a mapping')
		unknown = set(entry) - {'before', 'after', 'hourOffset'}
		if unknown:
			raise WordclockError(f'wordclock rule {where}: minute {rawKey!r} has no setting {", ".join(sorted(unknown))}')
		offset = entry.get('hourOffset', 0)
		if isinstance(offset, bool) or offset not in (0, 1):
			raise WordclockError(f'wordclock rule {where}: hourOffset is 0 or 1, not {offset!r}')
		minutes[minute] = {
			'before': _words(entry.get('before', []), f'minute {rawKey} before') if entry.get('before') else [],
			'after': _words(entry.get('after', []), f'minute {rawKey} after') if entry.get('after') else [],
			'hourOffset': int(offset),
		}
	if 0 not in minutes:
		raise WordclockError(f'wordclock rule {where}: minutes has no 0 entry')
	out = dict(data)
	out['grid'] = grid
	out['hours'] = hours
	out['it'] = it
	out['minutes'] = minutes
	if grid is not None:
		validateGrid(grid, out)
	return out


def requiredWords(rule: dict) -> List[str]:
	"""Every word the rule can use, in a stable order."""
	words = []
	seen = set()
	def add(items: Iterable[str]):
		for word in items:
			word = str(word).upper()
			if word not in seen:
				seen.add(word)
				words.append(word)
	add(rule.get('it', []))
	add(rule['hours'])
	for entry in rule['minutes'].values():
		add(entry['before'])
		add(entry['after'])
	return words


def findWord(grid: Sequence[str], word: str) -> List[Tuple[int, int]]:
	"""The first `(row, col)` cells of `word`, left to right on one row; raises when absent."""
	word = str(word).upper()
	for row, line in enumerate(grid):
		line = str(line).upper()
		start = line.find(word)
		if start >= 0:
			return [(row, start + i) for i in range(len(word))]
	raise WordclockError(f'wordclock grid cannot show {word!r}; put it left to right on one row')


def _findAfter(grid: Sequence[str], word: str, width: int, after: int):
	"""The first occurrence of `word` starting after flat index `after`, else its first occurrence."""
	word = str(word).upper()
	fallback = None
	for row, line in enumerate(grid):
		line = str(line).upper()
		start = 0
		while True:
			col = line.find(word, start)
			if col < 0:
				break
			first = row * width + col
			last = first + len(word) - 1
			if fallback is None:
				fallback = (row, col, last)
			if first > after:
				return row, col, last
			start = col + 1
	if fallback is None:
		raise WordclockError(f'wordclock grid cannot show {word!r}; put it left to right on one row')
	return fallback


def litCells(grid: Sequence[str], rule: dict, words: Sequence[str]) -> frozenset:
	"""The `(row, col)` cells lit by `words` in `grid`, in reading order.

	Each word lights the first occurrence that starts after the previous word's last cell, so a
	grid can carry both a minute word and an hour word (TEN, FIVE) and the phrase still reads in
	order; when there is no later occurrence it falls back to the word's first occurrence.
	"""
	if grid:
		width = len(grid[0])
		if any(len(r) != width for r in grid):
			raise WordclockError('wordclock grid rows are all the same length')
	else:
		width = 0
	cells = set()
	previous = -1
	for word in words:
		row, col, last = _findAfter(grid, word, width, previous)
		cells.update((row, col + i) for i in range(len(word)))
		previous = last
	return frozenset(cells)


def litIndices(grid: Sequence[str], cells: Iterable[Tuple[int, int]]) -> frozenset:
	"""Flat cell indices (`row * cols + col`) for a grid of `(row, col)` cells."""
	width = len(grid[0]) if grid else 0
	return frozenset(row * width + col for row, col in cells)


def validateGrid(grid: Sequence[str], rule: dict) -> None:
	"""Every row the same length, and every word the rule uses appears horizontally in it."""
	if not grid:
		raise WordclockError('wordclock needs a grid of letter rows')
	width = len(grid[0])
	if any(not isinstance(row, str) or not row for row in grid):
		raise WordclockError('wordclock grid rows are non-empty strings')
	if any(len(row) != width for row in grid):
		raise WordclockError('wordclock grid rows are all the same length')
	rows = [str(row).upper() for row in grid]
	missing = []
	for word in requiredWords(rule):
		try:
			findWord(rows, word)
		except WordclockError:
			missing.append(word)
	if missing:
		raise WordclockError(f'wordclock grid cannot show {", ".join(repr(w) for w in missing)}; '
		                     'put each word left to right on one row')


def minuteFive(hour: int, minute: int) -> Tuple[int, int]:
	"""`(hour, five-minute step)` after rounding the time to the nearest five minutes (ties up)."""
	hour = int(hour) % 24
	minute = int(minute)
	step = (minute + 2) // 5 * 5
	if step >= 60:
		step = 0
		hour = (hour + 1) % 24
	return hour, step


def minuteKey(moment) -> Tuple[int, int]:
	"""The five-minute phrase key `(hour, step)` for a datetime."""
	return minuteFive(moment.hour, moment.minute)


def phraseWords(rule: dict, hour: int, minute: int) -> List[str]:
	"""The words of the phrase at `hour:minute`, rounded to the nearest five minutes."""
	baseHour, step = minuteFive(hour, minute)
	entry = rule['minutes'].get(step)
	if entry is None:
		raise WordclockError(f'wordclock rule {rule.get("name", "?")!r} has no phrase for minute {step}')
	shifted = (baseHour + entry['hourOffset']) % 24
	hourWord = rule['hours'][shifted % 12]
	return [*rule.get('it', []), *entry['before'], hourWord, *entry['after']]


def phrase(rule: dict, hour: int, minute: int) -> str:
	"""The phrase at `hour:minute` as one string."""
	return ' '.join(phraseWords(rule, hour, minute))
