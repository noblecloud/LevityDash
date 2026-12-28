"""Why the Quick board works: counters of what triggered each sync and what it re-rendered, written as one JSON line a minute.

Off unless `LEVITY_QUICK_SYNC_LOG=/path/file.jsonl` is set (`LEVITY_QUICK_SYNC_EVERY` seconds, default 60). Every call is then a dictionary
update; without the variable `ON` is False and callers skip even that. Qt-free."""
import json
import os
import sys
import threading
import time
from collections import Counter

PATH = os.environ.get('LEVITY_QUICK_SYNC_LOG', '')
ON = bool(PATH)
EVERY = float(os.environ.get('LEVITY_QUICK_SYNC_EVERY', '60') or 60)
TOP = 14
#: Which process wrote a line: the dashboard file the process was started with, when argv names one.
WHO = next((os.path.basename(a) for a in sys.argv[1:] if a.endswith('.levity')), 'main')

_count: dict = {}
_weight: dict = {}
_lock = threading.Lock()
_started = time.monotonic()
_flushed = _started


def note(kind: str, key: str, weight: float = 0.0) -> None:
	"""Count one `kind` event named `key`, adding `weight` (pixels, bytes or milliseconds, whatever the kind says) to its total.

	Safe from any thread (the screenshot server's too) and never raises: a log must not break a sync or a screenshot."""
	if not ON:
		return
	try:
		with _lock:
			_count.setdefault(kind, Counter())[key] += 1
			if weight:
				_weight.setdefault(kind, Counter())[key] += weight
			due = time.monotonic() - _flushed >= EVERY
		if due:
			flush()
	except Exception:   # noqa: BLE001
		pass


def flush() -> None:
	"""Write the counters since the last flush as one line, tagged with the process id (the map window is a second process that
	inherits the variable and appends to the same file) and `argv`'s dashboard, and start counting again."""
	global _flushed
	try:
		with _lock:
			now = time.monotonic()
			line = {'pid': os.getpid(), 'who': WHO, 't': round(now - _started), 'span': round(now - _flushed)}
			for kind, counter in _count.items():
				weights = _weight.get(kind, {})
				line[kind] = {'total': sum(counter.values()), 'weight': round(sum(weights.values())) if weights else 0,
				              'top': [[k, n, round(weights.get(k, 0))] for k, n in counter.most_common(TOP)]}
			_count.clear()
			_weight.clear()
			_flushed = now
		with open(PATH, 'a') as f:
			f.write(json.dumps(line) + '\n')
	except Exception:   # noqa: BLE001
		pass
