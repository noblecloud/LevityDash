"""What a retro kind is: its table, look defaults, and how one cell is drawn.

A kind owns the shapes, material and motion of one old-school display (`blocks` here, and the
kinds of tasks 68-75). The shared `Retro` item owns the data, the cells and their layout, the
glyph fallback chain, the atlas, the flipbook cache, the shared timer, the states and the flaws.

Write a kind:

- add `resources/retro/<kind>.yaml` (or `resources/retro/<kind>/<layout>.yaml`), with `aspect`,
  `coverage`, `approximations` and its `glyphs`;
- subclass `RetroKind`, set `name` and `DEFAULT_LOOK`, implement `resolveStyle` (turn the look into
  plain colours/sizes, spreading `$tokens` from the active theme) and `drawCell`;
- for motion, set `TRANSITION = True` and implement `drawTransitionFrame(painter, rect, oldGlyph,
  newGlyph, t, ...)`; the shared item bakes every frame for the pair on a worker and plays it;
- register the instance in `kinds/__init__.py`.

The item calls `drawCell` with a `state`:
    lit            a character, lit
    ghost          an unlit ghost glyph (empty display, or `missing: dim`)
    blank          a powered-off cell (space without a glyph, unused place)
    missing-blank  a character with no glyph and `missing: blank`
    box            the kind's unknown glyph, lit (`missing: box`)
    placeholder    the loading placeholder (the first cell before any value)
"""
from __future__ import annotations

from typing import Any, Optional

from ..glyphs import GlyphTable, RetroError, loadTable

__all__ = ['RetroKind']


class RetroKind:
	"""Base class for a retro display kind."""

	name: str = ''
	title: str = ''
	DEFAULT_ASPECT: float = 0.6
	DEFAULT_GAP: float = 0.06
	DEFAULT_CELLS: int = 4
	#: Look defaults; `look:` on the item merges over these. A kind validates its own keys.
	DEFAULT_LOOK: dict = {}
	#: Kind-specific flaw defaults merged over the shared ones.
	DEFAULT_FLAWS: dict = {}
	#: Whether `on-overflow: shrink` is allowed (false for fixed-hardware looks).
	shrinkable: bool = True
	#: The `on-overflow` policy when the item does not set one (`scroll` for dots).
	DEFAULT_OVERFLOW: str = 'precision'
	#: The `align` when the item does not set one (`center` for dots, `right` for fixed cells).
	DEFAULT_ALIGN: str = 'right'
	#: True when `on-overflow: scroll` is a policy this kind understands (the dot matrix kind).
	SCROLL: bool = False
	#: True when the kind paints the whole display itself through `drawDisplay` (dots, wordclock)
	#: instead of the shared row of cells: a dot grid or a letter grid is not one row of cells.
	WHOLE: bool = False
	#: True when the kind draws from the clock or its own data, with no `key:` or `text:` (wordclock).
	SELF_SOURCED: bool = False
	#: True when the kind implements `drawTransitionFrame` (the shared pair flipbook).
	TRANSITION: bool = False
	#: False when the kind must keep its picture as it is when stale (a flap board cannot dim;
	#: the kind's `drawOverlay` shows an unlit lamp instead).
	DIM_ON_STALE: bool = True
	#: The sound cue a kind asks for on each transition step (`flap` for a split-flap board).
	STEP_CUE: Optional[str] = None
	#: An optional cue for a whole-board change, asked for once when many cells change together.
	BOARD_CUE: Optional[str] = None
	#: True when the kind reads the key's whole series through `polar.feed.openFeed` (the CRT scope).
	SERIES: bool = False

	# -- table --------------------------------------------------------------------------------

	def table(self, layout: Optional[str] = None) -> GlyphTable:
		"""This kind's glyph table, or the one for `layout`."""
		return loadTable(self.name, layout)

	def defaultLayout(self) -> Optional[str]:
		return None

	def tableLayout(self, look: Any) -> Optional[str]:
		"""A layout chosen from `look:` (a kind whose look picks the table, such as nixie's `tube`)."""
		return None

	def styleKey(self, look: dict, table: Optional[GlyphTable], upClose: bool):
		"""Extra plain values the baked picture depends on besides look/theme/size (light level, ...)."""
		return None

	def defaultCells(self, table: GlyphTable) -> int:
		return table.defaultCells or self.DEFAULT_CELLS

	# -- look ---------------------------------------------------------------------------------

	def normalizeLook(self, raw: Any, table: Optional[GlyphTable] = None) -> dict:
		"""Validate `look:` and merge it over `DEFAULT_LOOK`. Bad keys raise a ValueError."""
		if raw is None or raw == {}:
			return dict(self.DEFAULT_LOOK)
		if not isinstance(raw, dict):
			raise RetroError(f'{self.name} look is a mapping, not {raw!r}')
		unknown = set(raw) - set(self.DEFAULT_LOOK)
		if unknown:
			raise RetroError(f'{self.name} look has no setting {", ".join(sorted(map(str, unknown)))}; '
			                 f'it has: {", ".join(sorted(self.DEFAULT_LOOK))}')
		out = dict(self.DEFAULT_LOOK)
		out.update(raw)
		return out

	def resolveStyle(self, look: dict, table: Optional[GlyphTable], upClose: bool) -> dict:
		"""Turn a normalized look into plain, JSON-safe values (theme tokens resolved to colours).

		Called on the GUI thread before a glyph picture is baked or during a live paint.
		"""
		return dict(look)

	# -- drawing ------------------------------------------------------------------------------

	def validateLayout(self, layout: str) -> None:
		"""Validate a `layout:` name when the item sets one (a table the kind cannot load)."""
		if layout is not None:
			self.table(layout)

	def validateSteps(self, steps) -> None:
		"""Validate a kind's top-level `steps:` setting (the dekatron's ring positions)."""
		return None

	def validatePhrase(self, phrase: Optional[str]) -> None:
		return None

	def validateGridSetting(self, grid, phrase: Optional[str] = None, layout: Optional[str] = None) -> None:
		return None

	def drawDisplay(self, item, painter, rect, table: GlyphTable, style: dict, flaws: dict, upClose: bool,
	                mode: str, raw: Optional[str], stale: bool) -> None:
		"""Paint the whole display for a `WHOLE` kind.

		`mode` is `normal`, `loading` or `empty`; `raw` is the formatted text (or fixed text) for a
		normal reading; `stale` freezes motion and the item dims the whole picture.
		"""
		raise NotImplementedError(f'retro kind {self.name!r} is WHOLE but does not draw a display')

	def tick(self, item, now: float) -> bool:
		"""Called on each shared-clock tick while subscribed; True when the item should repaint.

		Default True keeps flicker and other slow motion repainting; a kind that only watches for a
		change (wordclock) returns False until something changes.
		"""
		return True

	def drawCell(self, painter, rect, glyph: Optional[str], state: str, style: dict, flaws: dict,
	             table: GlyphTable, upClose: bool) -> None:
		"""Draw one cell. `rect` is a `QRectF` in the painter's coordinates."""
		raise NotImplementedError(f'retro kind {self.name!r} does not draw cells')

	# -- motion (optional; see the shared pair flipbook) --------------------------------------

	def transitionFrames(self, look: dict) -> int:
		return 5

	def transitionDuration(self, look: dict) -> float:
		"""Seconds one character change takes."""
		try:
			return max(0.01, float(look.get('speed', 0.18)))
		except (TypeError, ValueError):
			return 0.18

	def drawTransitionFrame(self, painter, rect, oldGlyph: Optional[str], newGlyph: Optional[str], t: float,
	                        style: dict, flaws: dict, table: GlyphTable, upClose: bool) -> None:
		"""Draw a frame of a change from `oldGlyph` to `newGlyph` (`t` 0..1). Only with TRANSITION."""
		raise NotImplementedError(f'retro kind {self.name!r} has no transition frames')

	def transitionPath(self, look: dict, table: GlyphTable, oldGlyph: Optional[str],
	                   newGlyph: Optional[str]) -> list:
		"""The glyph keys a change passes through, inclusive (default: one pair, old then new).

		A split-flap board returns every card between the two, so the shared item plays one pair
		flip per card and the change takes `distance` x `speed` seconds.
		"""
		if oldGlyph == newGlyph:
			return [oldGlyph]
		return [oldGlyph, newGlyph]

	def transitionDelays(self, look: dict, table: GlyphTable, oldUses: tuple, newUses: tuple) -> dict:
		"""Per-cell start delays in seconds for a change (`{index: seconds}`), e.g. a drum carry."""
		return {}

	def maxActive(self, look: dict) -> Optional[int]:
		"""How many cells may animate at once (None: no cap); late cells start later."""
		return None

	def drawOverlay(self, item, painter, rect, table: GlyphTable, style: dict, flaws: dict, upClose: bool,
	                mode: str, stale: bool) -> None:
		"""Paint something on the item's frame after its cells (a flap board's stale lamp)."""
		return None

	def playCue(self, item, cue: str, volume: float, cell: Optional[int]) -> bool:
		"""Play one of this kind's cues; False when the kind ships no audio player."""
		return False

	def wantsTick(self, item) -> bool:
		"""True when the kind itself needs the shared slow timer (a slow breath, a phosphor glow)."""
		return False

	def wantsTickWhileStale(self, item) -> bool:
		"""True when a kind still needs ticks after the reading went stale (a CRT fading to baseline)."""
		return False

	def hasTransition(self, look: Optional[dict] = None) -> bool:
		"""True when this look animates a character change through `drawTransitionFrame`.

		The base is `TRANSITION`; a kind whose motion depends on its material (numitron on the
		reference `blocks` kind, task 69) overrides this and reads the normalized `look`.
		"""
		return bool(self.TRANSITION)

	def cellPad(self, style: dict) -> tuple:
		"""`(left, top, right, bottom)` picture padding round a cell, shares of its height.

		Zero for vector kinds; a material kind returns its material's `REACH` so the shared atlas
		bakes a padded picture and the glow is not clipped at the cell edge.
		"""
		return (0.0, 0.0, 0.0, 0.0)

	# -- helpers ------------------------------------------------------------------------------

	@staticmethod
	def glyphData(table: GlyphTable, glyph: Optional[str]) -> Any:
		return table.dataFor(glyph)
