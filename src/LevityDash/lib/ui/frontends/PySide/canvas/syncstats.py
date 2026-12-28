"""Why the Quick board works: counters of what triggered each sync and what it re-rendered, written as one JSON line a minute.

Off unless `LEVITY_QUICK_SYNC_LOG=/path/file.jsonl` is set (`LEVITY_QUICK_SYNC_EVERY` seconds, default 60). Every call is then a dictionary
update; without the variable `ON` is False and callers skip even that. Qt-free."""
import json
import os
import time
from collections import Counter

PATH = os.environ.get('LEVITY_QUICK_SYNC_LOG', '')
ON = bool(PATH)
EVERY = float(os.environ.get('LEVITY_QUICK_SYNC_EVERY', '60') or 60)
TOP = 14

_count: dict = {}
_weight: dict = {}
_started = time.monotonic()
_flushed = _started


def note(kind: str, key: str, weight: float = 0.0) -> None:
	"""Count one `kind` event named `key`, adding `weight` (pixels, bytes or milliseconds, whatever the kind says) to its total."""
	if not ON:
		return
	_count.setdefault(kind, Counter())[key] += 1
	if weight:
		_weight.setdefault(kind, Counter())[key] += weight
	if time.monotonic() - _flushed >= EVERY:
		flush()


def flush() -> None:
	global _flushed
	now = time.monotonic()
	line = {'t': round(now - _started), 'span': round(now - _flushed)}
	for kind, counter in _count.items():
		weights = _weight.get(kind, {})
		line[kind] = {'total': sum(counter.values()), 'weight': round(sum(weights.values())) if weights else 0,
		              'top': [[k, n, round(weights.get(k, 0))] for k, n in counter.most_common(TOP)]}
	_count.clear()
	_weight.clear()
	_flushed = now
	try:
		with open(PATH, 'a') as f:
			f.write(json.dumps(line) + '\n')
	except OSError:
		pass
