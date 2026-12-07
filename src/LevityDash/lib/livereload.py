"""Live reload, the Qt-free half: what a reload must know before it touches the board.

A dashboard file is edited by hand while the app runs. Three rules make that safe:

1. **Check first.** `prepare` reads the text the way a load would (YAML, presets, variables) without
   touching the scene. A file that does not parse never reaches the board.
2. **Keep the last good.** A `Checkpoint` is the text of the last file that built cleanly, saved *beside*
   the dashboard in the cache folder (not in the file, not in the config), with a table of the items in it.
   If a reload still fails once built (an item raised, an error tile appeared) the board goes back to it,
   and so does a start-up whose file will not parse.
3. **Say what changed.** The table (`index`) gives every item a stable id (its `name:` when it has one, else
   its type, key and place in the tree), so `diff` can tell "3 changed, 1 added" and a reload can match
   an edited item to the live one by name rather than by where it sits.

The file stays plain YAML. The checkpoint is disposable: delete the cache folder and nothing is lost but the fallback.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

__all__ = ['ReloadError', 'Checkpoint', 'CheckpointStore', 'Change', 'textHash', 'index', 'diff', 'describe', 'readStable', 'unusedKeys']

#: Bumped when the sidecar's shape changes; an older file is ignored, not migrated.
VERSION = 1

#: Item keys that say what an item is, in the order they are tried when it has no `name:`.
_LABEL_KEYS = ('key', 'text', 'title', 'format', 'layer')

#: Keys whose value is a list of child items.
_CHILD_KEYS = ('items',)


class ReloadError(Exception):
	"""A file that must not reach the board, with a one-line reason the user can act on."""


def textHash(text: str | bytes) -> str:
	data = text.encode('utf-8') if isinstance(text, str) else text
	return hashlib.sha256(data).hexdigest()


def readStable(path: Path | str, settle: float = 0.05, attempts: int = 5) -> Optional[str]:
	"""The text of `path` once two reads a moment apart agree, or None when it never settles or is gone.

	An editor that saves in place truncates then writes, so a read between the two sees half a file; an
	atomic replace never shows it. Waiting for two equal stats and reads covers both.
	"""
	path = Path(path)
	last = None
	for _ in range(attempts):
		try:
			before = path.stat()
			data = path.read_bytes()
			time.sleep(settle)
			after = path.stat()
		except OSError:
			return None
		if (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns) and len(data) == after.st_size:
			if data == last or last is None:
				try:
					return data.decode('utf-8')
				except UnicodeDecodeError as error:
					raise ReloadError(f'{path.name} is not UTF-8 text ({error.reason})') from error
		last = data
	return None


# ------------------------------------------------------------------ the item table

def _items(state: Any) -> list:
	"""The top-level items of a dashboard: the root is a list in some files and a mapping with `items:` in others."""
	if isinstance(state, dict):
		for key in _CHILD_KEYS:
			if isinstance(state.get(key), list):
				return state[key]
		return []
	return state if isinstance(state, list) else []


def _label(item: dict) -> str:
	for key in _LABEL_KEYS:
		value = item.get(key)
		if isinstance(value, dict):
			value = value.get('text') or value.get('key')
		if isinstance(value, (str, int, float)) and str(value).strip():
			return str(value).strip()[:60]
	return ''


def _geometry(item: dict) -> str:
	geometry = item.get('geometry')
	if isinstance(geometry, dict):
		return ' '.join(f'{k}={geometry[k]}' for k in ('x', 'y', 'width', 'height') if k in geometry)
	if isinstance(geometry, (list, tuple)):
		return ' '.join(str(v) for v in geometry)
	return ''


def index(state: Any) -> list[dict]:
	"""The compiled table of a dashboard: one row per item, depth first.

	`id` is the item's `name:` when it has one (a name is the label a person chose, so it survives a move
	or a reorder) and otherwise `<type>:<label>` with `#n` after it when that repeats. `path` is the place in the
	tree (`2/0/5`), `digest` a hash of the item's own text (children excluded, they have rows of their own).
	"""
	rows: list[dict] = []
	seen: dict[str, int] = {}

	def walk(items: Iterable, trail: tuple[int, ...], parent: str):
		for position, item in enumerate(items):
			if not isinstance(item, dict):
				continue
			here = trail + (position,)
			kind = str(item.get('type', 'text' if 'key' in item else 'group')).split('.')[0]
			label = _label(item)
			name = item.get('name') if isinstance(item.get('name'), str) and item.get('name').strip() else None
			base = name or (f'{kind}:{label}' if label else kind)
			if parent and not name:
				base = f'{parent}>{base}'
			count = seen.get(base, 0)
			seen[base] = count + 1
			ident = base if count == 0 else f'{base}#{count + 1}'
			own = {k: v for k, v in item.items() if k not in _CHILD_KEYS}
			rows.append({
				'id': ident, 'path': '/'.join(map(str, here)), 'type': kind, 'label': label,
				'named': name is not None, 'geometry': _geometry(item),
				'digest': hashlib.sha1(json.dumps(own, sort_keys=True, default=str).encode()).hexdigest()[:12],
			})
			for key in _CHILD_KEYS:
				if isinstance(item.get(key), list):
					walk(item[key], here, ident)

	walk(_items(state), (), '')
	return rows


@dataclass
class Change:
	added: list[str] = field(default_factory=list)
	removed: list[str] = field(default_factory=list)
	changed: list[str] = field(default_factory=list)
	moved: list[str] = field(default_factory=list)

	def __bool__(self) -> bool:
		return bool(self.added or self.removed or self.changed or self.moved)

	def __str__(self) -> str:
		parts = [f'{len(rows)} {word}' for word, rows in (('added', self.added), ('removed', self.removed), ('changed', self.changed), ('moved', self.moved)) if rows]
		return ', '.join(parts) if parts else 'nothing changed'


def diff(old: list[dict], new: list[dict]) -> Change:
	"""What differs between two item tables, matched by id."""
	before = {row['id']: row for row in old}
	after = {row['id']: row for row in new}
	result = Change()
	for ident, row in after.items():
		if ident not in before:
			result.added.append(ident)
		elif before[ident]['digest'] != row['digest']:
			result.changed.append(ident)
		elif before[ident]['path'] != row['path']:
			result.moved.append(ident)
	result.removed = [ident for ident in before if ident not in after]
	return result


def describe(change: Change, limit: int = 4) -> str:
	"""A line for the log or a status bar: the counts and the first few ids."""
	if not change:
		return 'no item changed'
	names = [*change.changed, *change.added, *change.removed, *change.moved][:limit]
	more = len(change.changed) + len(change.added) + len(change.removed) + len(change.moved) - len(names)
	return f"{change}: {', '.join(names)}" + (f' and {more} more' if more > 0 else '')


def unusedKeys(text: str) -> list[str]:
	"""Placeholder for a future lint; a reload reports nothing here yet."""
	return []


# ------------------------------------------------------------------ the checkpoint sidecar

@dataclass
class Checkpoint:
	source: str
	digest: str
	text: str
	items: list[dict]
	savedAt: float

	def toJSON(self) -> dict:
		return {'version': VERSION, 'source': self.source, 'digest': self.digest, 'text': self.text, 'items': self.items, 'savedAt': self.savedAt}


class CheckpointStore:
	"""One JSON sidecar per dashboard file, in a folder of its own (the app's cache folder in practice)."""

	def __init__(self, folder: Path | str):
		self.folder = Path(folder)

	def _file(self, source: Path | str) -> Path:
		source = Path(source).absolute()
		return self.folder / f'{source.stem}-{hashlib.sha1(str(source).encode()).hexdigest()[:8]}.json'

	def load(self, source: Path | str) -> Optional[Checkpoint]:
		try:
			data = json.loads(self._file(source).read_text(encoding='utf-8'))
			if data.get('version') != VERSION or not isinstance(data.get('text'), str):
				return None
			return Checkpoint(data['source'], data['digest'], data['text'], list(data.get('items', [])), float(data.get('savedAt', 0)))
		except (OSError, ValueError, KeyError, TypeError):
			return None

	def save(self, source: Path | str, text: str, state: Any) -> Checkpoint:
		checkpoint = Checkpoint(str(Path(source).absolute()), textHash(text), text, index(state), time.time())
		self.folder.mkdir(parents=True, exist_ok=True)
		target = self._file(source)
		# Written beside and renamed over, so a crash mid-write never leaves half a checkpoint as the only fallback.
		fd, temp = tempfile.mkstemp(prefix=target.stem, suffix='.tmp', dir=self.folder)
		try:
			with os.fdopen(fd, 'w', encoding='utf-8') as file:
				json.dump(checkpoint.toJSON(), file, ensure_ascii=False)
			os.replace(temp, target)
		except BaseException:
			Path(temp).unlink(missing_ok=True)
			raise
		return checkpoint

	def forget(self, source: Path | str) -> None:
		self._file(source).unlink(missing_ok=True)
