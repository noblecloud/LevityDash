"""Glyph tables for `type: retro`: one small YAML file per kind (or per layout).

A table says what a character lights::

    kind: blocks
    aspect: 0.60                  # cell width / height; the item letterboxes to this
    gap: 0.08                     # space between cells, a share of the cell height
    coverage: "0123456789A-Z-."   # the characters it can show (optional: derived from glyphs)
    approximations: {é: E, µ: U}  # characters it cannot show, mapped to one it can
    glyphs:
      A: [a, b, c, e, f, g]       # the glyph data, in whatever form this kind draws
      box: ...                    # the kind's unknown glyph
      placeholder: ...            # the loading placeholder (optional)

The top-level character form is accepted too (the brief's `A: [a,b,c,e,f,g]`): every key that is
not one of the reserved metadata keys is a glyph. A table lists a `coverage` (the characters it can
show) and an `approximations` map; the glyph values are opaque to the shared model -- only the kind
that owns the table knows how to draw them.

The fallback chain for one character, in order: exact, fold case (lower to upper where the table is
upper only), the table's approximations, then the item's `missing:` policy (`blank`, `dim`, `box`).
The shared model resolves the text; a kind draws the glyph keys it gets.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, List, Optional, Sequence

import yaml

from LevityDash.lib.log import LevityPluginLog

__all__ = [
	'RetroError', 'GlyphTable', 'GlyphUse', 'RESOURCES', 'tableFiles', 'loadTable', 'resolveText',
	'resetMissingLog', 'MISSING', 'dashText',
]

log = LevityPluginLog.getChild('Retro')

#: `src/LevityDash/resources/retro`: `glyphs.py` sits at `.../Displays/retro/glyphs.py`.
RESOURCES = Path(__file__).resolve().parents[7] / 'resources' / 'retro'

#: Keys that are table metadata, not glyphs (so the top-level glyph form can tell them apart).
RESERVED = frozenset({
	'kind', 'title', 'name', 'description', 'note', 'aspect', 'gap', 'coverage', 'approximations',
	'glyphs', 'parts', 'ghost', 'placeholder', 'default-cells', 'default_layout',
})

#: The `missing:` policies a character with no glyph may take.
MISSING = ('blank', 'dim', 'box')

#: Characters already reported as missing, once per (kind, character) at INFO, never per frame.
_warned: set = set()


def resetMissingLog() -> None:
	"""Forget the characters already reported missing (for tests)."""
	_warned.clear()


class RetroError(ValueError):
	"""A retro table, kind or setting the item cannot use."""


@dataclass(frozen=True)
class GlyphUse:
	"""One resolved character: the glyph key the kind should draw and how it was chosen.

	`status` is `exact`, `folded`, `approximated`, `missing-blank`, `missing-dim`,
	`missing-box` or `blank` (a space the table has no glyph for).
	"""
	char: str
	glyph: Optional[str]
	status: str

	@property
	def missing(self) -> bool:
		return self.status.startswith('missing')


@dataclass(frozen=True)
class GlyphTable:
	kind: str
	id: str
	aspect: float
	gap: float
	coverage: frozenset
	approximations: dict
	glyphs: dict
	ghostKey: Optional[str]
	placeholderKey: Optional[str]
	boxKey: Optional[str]
	defaultCells: int
	parts: dict = field(default_factory=dict)
	upperOnly: bool = True
	path: Optional[Path] = None
	data: Any = None   # raw YAML, for kinds with extra geometry

	def has(self, key: Optional[str]) -> bool:
		return key is not None and key in self.glyphs

	def dataFor(self, key: Optional[str]) -> Any:
		return self.glyphs.get(key) if key is not None else None

	def canShow(self, char: str, _depth: int = 0) -> bool:
		"""Whether `char` resolves to a glyph without falling through to `missing:`."""
		if _depth > 4:
			return False
		if char in self.coverage and char in self.glyphs:
			return True
		if self.upperOnly and len(char) == 1 and char.islower() and char.upper() in self.glyphs and char.upper() in self.coverage:
			return True
		if char in self.approximations:
			target = self.approximations[char]
			if target in self.glyphs and (len(target) != 1 or target in self.coverage):
				return True
			if self.upperOnly and len(target) == 1 and target.islower() and target.upper() in self.glyphs:
				return True
			return self.canShow(target, _depth + 1)
		return False

	def resolveChar(self, char: str, missing: str = 'blank', _depth: int = 0) -> GlyphUse:
		"""The fallback chain for one character. Never raises; logs a missing glyph once."""
		if char in self.glyphs and (len(char) != 1 or char in self.coverage):
			return GlyphUse(char, char, 'exact')
		if char == ' ' and ' ' not in self.glyphs:
			return GlyphUse(char, None, 'blank')
		if self.upperOnly and len(char) == 1 and char.islower() and char.upper() in self.glyphs and char.upper() in self.coverage:
			return GlyphUse(char, char.upper(), 'folded')
		if char in self.approximations and _depth < 4:
			target = self.approximations[char]
			if target in self.glyphs and (len(target) != 1 or target in self.coverage):
				return GlyphUse(char, target, 'approximated')
			if self.upperOnly and len(target) == 1 and target.islower() and target.upper() in self.glyphs:
				return GlyphUse(char, target.upper(), 'approximated')
			if self.canShow(target):
				return GlyphUse(char, self.resolveGlyphKey(target), 'approximated')
		return self._missingUse(char, missing)

	def resolveGlyphKey(self, target: str, _depth: int = 0) -> Optional[str]:
		"""The glyph key an approximation target finally lands on (or None)."""
		if target in self.glyphs and (len(target) != 1 or target in self.coverage):
			return target
		if self.upperOnly and len(target) == 1 and target.islower() and target.upper() in self.glyphs:
			return target.upper()
		if target in self.approximations and _depth < 4:
			return self.resolveGlyphKey(self.approximations[target], _depth + 1)
		return None

	def _missingUse(self, char: str, missing: str) -> GlyphUse:
		if missing == 'dim':
			self._noteMissing(char, missing)
			return GlyphUse(char, self.boxKey, 'missing-dim')
		if missing == 'box':
			self._noteMissing(char, missing)
			return GlyphUse(char, self.boxKey, 'missing-box')
		self._noteMissing(char, 'blank')
		return GlyphUse(char, None, 'missing-blank')

	def _noteMissing(self, char: str, policy: str) -> None:
		key = (self.kind, char)
		if key in _warned:
			return
		_warned.add(key)
		log.info(f'retro {self.kind}: no glyph for {char!r}; using missing: {policy}')

	# -- construction -------------------------------------------------------------------------

	@classmethod
	def fromDict(cls, data: Any, kind: str, id: Optional[str] = None, path: Optional[Path] = None) -> 'GlyphTable':
		if not isinstance(data, dict):
			raise RetroError(f'retro table {id or kind}: expected a mapping, got {type(data).__name__}')
		own = {k: v for k, v in data.items() if k not in RESERVED}
		if 'glyphs' in data:
			if not isinstance(data['glyphs'], dict):
				raise RetroError(f'retro table {id or kind}: glyphs must be a mapping')
			glyphs = dict(data['glyphs'])
		else:
			glyphs = dict(own)
		if not glyphs:
			raise RetroError(f'retro table {id or kind}: no glyphs')
		for key in glyphs:
			if not isinstance(key, str) or not key:
				raise RetroError(f'retro table {id or kind}: glyph key {key!r} is not a non-empty string')
		aspect = data.get('aspect', 0.6)
		try:
			aspect = float(aspect)
		except (TypeError, ValueError):
			raise RetroError(f'retro table {id or kind}: aspect must be a number, not {aspect!r}') from None
		if not 0 < aspect <= 5:
			raise RetroError(f'retro table {id or kind}: aspect is a cell width / height above 0 (0.6 is common), not {aspect!r}')
		gap = data.get('gap', 0.06)
		try:
			gap = float(gap)
		except (TypeError, ValueError):
			raise RetroError(f'retro table {id or kind}: gap must be a number, not {gap!r}') from None
		if not 0 <= gap <= 0.5:
			raise RetroError(f'retro table {id or kind}: gap is a share of the cell height from 0 to 0.5, not {gap!r}')
		if 'coverage' in data and data['coverage'] is not None:
			raw = data['coverage']
			if isinstance(raw, str):
				chars = list(raw)
			elif isinstance(raw, (list, tuple)):
				chars = [str(c) for c in raw]
			else:
				raise RetroError(f'retro table {id or kind}: coverage is a string of characters or a list, not {raw!r}')
			# A whole string that comes from YAML's block form may carry a trailing newline; drop newlines only.
			chars = [c for c in chars if c not in ('\n', '\r')]
			missing = sorted({c for c in chars if c not in glyphs})
			if missing:
				raise RetroError(f'retro table {id or kind}: coverage lists {", ".join(repr(c) for c in missing)} but there is no glyph for it')
			coverage = frozenset(chars)
		else:
			coverage = frozenset(k for k in glyphs if len(k) == 1)
		approx = {}
		rawApprox = data.get('approximations') or {}
		if not isinstance(rawApprox, dict):
			raise RetroError(f'retro table {id or kind}: approximations must be a mapping of character to glyph')
		for char, target in rawApprox.items():
			char = str(char)
			if len(char) != 1:
				raise RetroError(f'retro table {id or kind}: approximation {char!r} is not one character')
			if not isinstance(target, str) or not target:
				raise RetroError(f'retro table {id or kind}: approximation for {char!r} must name a glyph, not {target!r}')
			approx[char] = target
		parts = data.get('parts') or {}
		if not isinstance(parts, dict):
			raise RetroError(f'retro table {id or kind}: parts must be a mapping')
		ghost = data.get('ghost')
		if ghost is not None:
			if str(ghost) not in glyphs:
				raise RetroError(f'retro table {id or kind}: ghost names {ghost!r}, which is not a glyph')
			ghostKey = str(ghost)
		else:
			ghostKey = '8' if '8' in glyphs else next((k for k in glyphs if len(k) == 1 and k.isdigit()), None)
			if ghostKey is None:
				ghostKey = ' ' if ' ' in glyphs else None
		placeholder = data.get('placeholder')
		if placeholder is not None:
			if str(placeholder) not in glyphs:
				raise RetroError(f'retro table {id or kind}: placeholder names {placeholder!r}, which is not a glyph')
			placeholderKey = str(placeholder)
		else:
			placeholderKey = 'placeholder' if 'placeholder' in glyphs else ('box' if 'box' in glyphs else ghostKey)
		boxKey = 'box' if 'box' in glyphs else ('missing' if 'missing' in glyphs else None)
		defaultCells = data.get('default-cells', 4)
		try:
			defaultCells = int(defaultCells)
		except (TypeError, ValueError):
			raise RetroError(f'retro table {id or kind}: default-cells must be a whole number, not {defaultCells!r}') from None
		if defaultCells < 1:
			raise RetroError(f'retro table {id or kind}: default-cells must be 1 or more, not {defaultCells!r}')
		upperOnly = not any(len(k) == 1 and k.isalpha() and k.islower() for k in glyphs)
		probe = cls(kind=kind, id=id or kind, aspect=aspect, gap=gap, coverage=coverage,
		            approximations=approx, glyphs=glyphs, ghostKey=ghostKey, placeholderKey=placeholderKey,
		            boxKey=boxKey, defaultCells=defaultCells, parts=parts, upperOnly=upperOnly, path=path, data=data)
		for char, target in approx.items():
			# A target may be a named glyph (`ring`) or a character that folds above.
			if probe.resolveGlyphKey(target) is None:
				raise RetroError(f'retro table {id or kind}: approximation {char!r} -> {target!r} names no glyph')
		table = cls(kind=kind, id=id or kind, aspect=aspect, gap=gap, coverage=coverage,
		            approximations=approx, glyphs=glyphs, ghostKey=ghostKey, placeholderKey=placeholderKey,
		            boxKey=boxKey, defaultCells=defaultCells, parts=parts, upperOnly=upperOnly, path=path, data=data)
		return table


def tableFiles(kind: Optional[str] = None) -> list[Path]:
	"""Every `.yaml` table under `resources/retro`, or the files of one kind."""
	root = RESOURCES if kind is None else RESOURCES / kind
	if not root.exists():
		return []
	files = [p for p in root.rglob('*.yaml') if p.is_file()]
	if kind is None:
		# A single-file table for a kind sits at the root too (`blocks.yaml`).
		files = sorted({p for p in files})
	return sorted(files)


def _available(kind: str) -> list[str]:
	names = []
	for path in tableFiles(kind):
		rel = path.relative_to(RESOURCES / kind)
		names.append(rel.with_suffix('').as_posix())
	flat = RESOURCES / f'{kind}.yaml'
	if flat.is_file():
		names = sorted(set(names) | {kind})
	return names


def loadTable(kind: str, layout: Optional[str] = None) -> GlyphTable:
	"""Load `<kind>.yaml`, or `<kind>/<layout>.yaml` for a layout name."""
	candidates: list[Path] = []
	if layout is not None and str(layout).strip():
		name = str(layout).strip()
		candidates = [RESOURCES / kind / f'{name}.yaml', RESOURCES / kind / f'{name}.yml',
		              RESOURCES / f'{kind}-{name}.yaml']
	else:
		candidates = [RESOURCES / f'{kind}.yaml', RESOURCES / f'{kind}.yml',
		              RESOURCES / kind / 'default.yaml', RESOURCES / kind / 'default.yml']
	path = next((p for p in candidates if p.is_file()), None)
	if path is None:
		have = _available(kind)
		if layout is not None:
			raise RetroError(f'retro kind {kind!r} has no table {layout!r}' + (f'; it has: {", ".join(have)}' if have else ''))
		raise RetroError(f'retro kind {kind!r} has no glyph table in {RESOURCES}' + (f'; it has: {", ".join(have)}' if have else ''))
	try:
		data = yaml.safe_load(path.read_text())
	except Exception as error:  # noqa: BLE001 - a broken table names the file
		raise RetroError(f'retro table {path.name} could not be read: {error}') from None
	try:
		rel = path.relative_to(RESOURCES).with_suffix('').as_posix()
	except ValueError:
		rel = path.stem
	return GlyphTable.fromDict(data, kind=kind, id=rel, path=path)


def layoutNames(kind: str) -> list[str]:
	"""The layouts (table names) a kind ships, for errors and docs."""
	names = set()
	for path in tableFiles(kind):
		try:
			rel = path.relative_to(RESOURCES / kind)
		except ValueError:
			continue
		names.add(rel.with_suffix('').as_posix())
	return sorted(names)


def resolveText(text: str, table: GlyphTable, missing: str = 'blank') -> List[GlyphUse]:
	"""Resolve every character of `text` through the fallback chain."""
	if missing not in MISSING:
		raise ValueError(f'missing is one of {", ".join(MISSING)}, not {missing!r}')
	return [table.resolveChar(ch, missing) for ch in text]


def spaceUse(table: GlyphTable) -> GlyphUse:
	"""A padding cell: the table's space glyph when it has one, else a blank cell."""
	if table.has(' ') and ' ' in table.coverage:
		return GlyphUse(' ', ' ', 'exact')
	return GlyphUse(' ', None, 'blank')


def dashText(cells: int, table: GlyphTable, align: str = 'right') -> str:
	"""`----` when the display can show a dash, else `OFL` (as a calculator would), else dashes again.

	The result is exactly `cells` characters; characters the table cannot show still go through
	`missing:` when resolved.
	"""
	cells = max(1, int(cells))
	if table.canShow('-'):
		return '-' * cells
	if cells >= 3 and all(table.canShow(c) for c in 'OFL'):
		text = 'OFL'
		if align == 'left':
			return text.ljust(cells)[:cells]
		if align == 'center':
			return text.center(cells)[:cells]
		return text.rjust(cells)[:cells]
	return '-' * cells


def padText(text: str, cells: int, align: str = 'right') -> str:
	"""Pad or crop `text` to exactly `cells` places."""
	if len(text) >= cells:
		return text[:cells]
	if align == 'left':
		return text.ljust(cells)
	if align == 'center':
		return text.center(cells)
	return text.rjust(cells)
