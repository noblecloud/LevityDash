"""The retro kinds that are built in, by name.

A kind is a `RetroKind` (see `kinds/base.py`) that knows how to draw its cells. It registers
itself when its module is imported (`kinds/__init__.py` imports every kind module). `type: retro`
asks for one by its `kind:` name; an unknown name is an error tile naming the ones that exist.
"""
from __future__ import annotations

from .glyphs import RetroError

__all__ = ['KINDS', 'register', 'getKind', 'kindNames']

KINDS: Dict[str, object] = {}


def register(kind) -> object:
	name = str(getattr(kind, 'name', '')).strip().lower()
	if not name:
		raise RetroError('a retro kind needs a name')
	if name in KINDS and KINDS[name] is not kind:
		raise RetroError(f'retro kind {name!r} is already registered')
	KINDS[name] = kind
	return kind


def kindNames() -> list:
	return sorted(KINDS)


def getKind(name: object):
	"""The kind called `name`; unknown names raise with the names that exist."""
	key = str(name if name is not None else '').strip().lower()
	if not key:
		raise RetroError(f'retro needs a kind: one of {", ".join(kindNames())}')
	kind = KINDS.get(key)
	if kind is None:
		raise RetroError(f'unknown retro kind {name!r}; known kinds: {", ".join(kindNames())}')
	return kind
