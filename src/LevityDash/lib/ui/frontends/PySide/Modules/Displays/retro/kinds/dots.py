"""`kind: dots`: dot-matrix and flip-dot boards (tables `dots/5x7.yaml` and `dots/7x9.yaml`).

```yaml
- type: retro
  kind: dots
  text: '{environment.condition.text}'
  grid: {cols: 64, rows: 16}      # a dot grid; characters are 5x7 (or 7x9) plus a one-dot gap
  look: {mode: led, shape: round, pitch: 0.9, on: '#ffb000', off: auto, background: '#15120d'}
  scroll: {when: overflow, speed: 6}   # dots per second
```

- `mode: led` is a lit LED matrix (bright dots with a faint halo); `lcd` is a flat dot panel (no
  halo); `flip` is the bus-sign board: every dot is a black/bright disc and a change flips the
  changed discs over in a wave, row by row.
- `shape: round | square`, `pitch` (0.2..1, share of a dot slot the dot fills), `on`, `off`
  (`auto` is a faint version of `on`, or black for flip), `background` (`none` leaves the board
  showing through), `glow` (0..1 halo; lcd is flat), `wave` (seconds the flip wave takes).
- Text is drawn into the dot grid: `\n` makes another line while it fits; text wider than the grid
  scrolls (the dots-specific `on-overflow: scroll` default) or follows `on-overflow: precision |
  dashes` when scroll is off. A scroll is a baked strip image blitted a dot at a time, and a flip
  wave only animates the dots whose state changed, row by row.
- The dot itself is drawn with `Marks`' `Ink` dot helper, the same one `marks` uses.

Characters come from our own bitmap tables (ASCII + Latin-1 approximations, see
`resources/retro/dots/README.md`); a character the table cannot show follows `missing:`.
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Any, Iterable, Optional, Sequence

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib.ui.colors import Color
from ...Marks import Ink
from ..atlas import renderPicture
from ..glyphs import GlyphTable, RetroError, resolveText
from ..model import canonical, cellRandom, flawKey, gridLayout, prepare
from .base import RetroKind

__all__ = ['DotsKind', 'DOTS', 'resolveDotLook', 'dotStyle', 'glyphShape', 'glyphRows', 'drawGlyphCell']

_LOOK_KEYS = ('mode', 'shape', 'pitch', 'on', 'off', 'background', 'glow', 'wave')
_MODES = ('led', 'flip', 'lcd')
_SHAPES = ('round', 'square')
DEFAULT_GRID = {'cols': 64, 'rows': 16}
DEFAULT_SCROLL_SPEED = 6.0


def _hex(spec: Any, fallback: str) -> str:
	"""A colour setting (hex, name or `$token`) as #AARRGGBB, or `fallback` for none/empty."""
	if spec is None:
		return fallback
	if isinstance(spec, str) and spec.strip().lower() in ('', 'none', 'transparent'):
		return '#00000000'
	try:
		color = Color.decode(spec).QColor
	except Exception:  # noqa: BLE001 - a bad colour must not stop a paint
		return fallback
	if not color.isValid():
		return fallback
	return color.name(QColor.NameFormat.HexArgb)


def _number(name: str, value, low: float, high: float) -> float:
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		raise RetroError(f'dots look: {name} is a number from {low:g} to {high:g}, not {value!r}')
	value = float(value)
	if not low <= value <= high:
		raise RetroError(f'dots look: {name} is from {low:g} to {high:g}, not {value!r}')
	return value


def glyphRows(data: Any, where: str = 'glyph') -> tuple:
	"""A glyph's bitmap as rows of '0'/'1' (a non-empty, rectangular bitmap)."""
	if not isinstance(data, (list, tuple)) or not data:
		raise RetroError(f'dots table: {where} is a list of rows of 0/1, not {data!r}')
	rows = []
	for row in data:
		if isinstance(row, str):
			text = row.strip()
		elif isinstance(row, (list, tuple)):
			text = ''.join('1' if v else '0' for v in row)
		else:
			raise RetroError(f'dots table: {where} has a row that is not 0/1 text: {row!r}')
		if not text or any(c not in '01' for c in text):
			raise RetroError(f'dots table: {where} has a row that is not 0/1: {row!r}')
		rows.append(text)
	width = max(len(r) for r in rows)
	if any(len(r) != width for r in rows):
		raise RetroError(f'dots table: {where} rows are all the same width')
	return tuple(rows)


_SHAPES_CACHE: dict = {}


def glyphShape(table: GlyphTable) -> tuple:
	"""`(width, height)` in dots of this table's glyphs; checks every glyph is a valid bitmap once."""
	key = (table.kind, table.id, str(table.path))
	shape = _SHAPES_CACHE.get(key)
	if shape is not None:
		return shape
	width = height = None
	for glyph, data in table.glyphs.items():
		rows = glyphRows(data, f'{table.id} glyph {glyph!r}')
		w, h = len(rows[0]), len(rows)
		if width is None:
			width, height = w, h
		elif (w, h) != (width, height):
			raise RetroError(f'dots table {table.id}: glyph {glyph!r} is {w}x{h} dots, not {width}x{height}')
	if width is None:
		raise RetroError(f'dots table {table.id}: no glyphs')
	shape = (width, height)
	_SHAPES_CACHE[key] = shape
	return shape


_ROW_CACHE: dict = {}


def _rows(table: GlyphTable, glyph: Optional[str]) -> Optional[tuple]:
	if glyph is None:
		return None
	key = (table.id, glyph)
	if key in _ROW_CACHE:
		return _ROW_CACHE[key]
	data = table.dataFor(glyph)
	if data is None:
		return None
	rows = glyphRows(data, f'{table.id} glyph {glyph!r}')
	_ROW_CACHE[key] = rows
	return rows


def _autoOff(mode: str, onHex: str, backgroundHex: str) -> str:
	if mode == 'flip':
		return '#ff141412'
	on = QColor(onHex)
	bg = QColor(backgroundHex)
	if not bg.isValid() or bg.alpha() == 0:
		bg = QColor('#ff000000')
	r = round(on.red() * 0.25 + bg.red() * 0.75)
	g = round(on.green() * 0.25 + bg.green() * 0.75)
	b = round(on.blue() * 0.25 + bg.blue() * 0.75)
	return QColor(r, g, b, 255).name(QColor.NameFormat.HexArgb)


def resolveDotLook(look: dict, table: Optional[GlyphTable], upClose: bool) -> dict:
	"""Turn a normalized dots-style look into plain, JSON-safe values (colours resolved)."""
	style = dict(look)
	mode = str(look.get('mode', 'led'))
	background = _hex(look.get('background'), '#ff15120d')
	on = _hex(look.get('on'), '#ffffb000')
	offSpec = look.get('off')
	if offSpec is None or (isinstance(offSpec, str) and offSpec.strip().lower() == 'auto'):
		off = _autoOff(mode, on, background)
	else:
		off = _hex(offSpec, '#ff3a3122')
	style.update({
		'mode': mode,
		'shape': 'round' if mode == 'flip' else str(look.get('shape', 'round')),
		'pitch': float(look.get('pitch', 0.9)),
		'on': on,
		'off': off,
		'background': background,
		'glow': 0.0 if mode == 'lcd' else float(look.get('glow', 0.35)),
		'wave': float(look.get('wave', 0.45)),
	})
	return style


def dotStyle(kind: RetroKind, raw: Any, table: Optional[GlyphTable], upClose: bool) -> dict:
	"""Normalize a dots-style look for `kind` (dots and wordclock share the colour helper)."""
	return resolveDotLook(kind.normalizeLook(raw, table), table, upClose)


# -- dot drawing -------------------------------------------------------------------------------

def _ink(painter: QPainter, color: QColor) -> Ink:
	"""The `Marks` dot helper, pointed at this painter and colour."""
	return Ink(painter, QRectF(0, 0, 1, 1), color, color, None, '', weight=1.0, labels=False)


def _paintDot(painter: QPainter, ink: Ink, cx: float, cy: float, radius: float, color: QColor, shape: str,
              glow: float = 0.0) -> None:
	if radius <= 0:
		return
	if glow > 0:
		halo = QColor(color)
		halo.setAlphaF(max(0.0, min(1.0, glow * 0.16 * color.alphaF())))
		hr = radius * (1.35 + 0.45 * glow)
		if shape == 'round':
			ink.dot(cx, cy, hr, halo)
		else:
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(halo)
			painter.drawRect(QRectF(cx - hr, cy - hr, hr * 2, hr * 2))
	if shape == 'round':
		ink.dot(cx, cy, radius, color)
	else:
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(color)
		painter.drawRect(QRectF(cx - radius, cy - radius, radius * 2, radius * 2))


def _paintBits(painter: QPainter, ink: Ink, originX: float, originY: float, pitchPx: float, bits: Iterable,
               style: dict, color: QColor, glow: float) -> None:
	"""Paint a set of `(col, row)` dots at `pitchPx` each from `(originX, originY)`."""
	shape = style.get('shape', 'round')
	radius = 0.5 * float(style.get('pitch', 0.9)) * pitchPx
	for x, y in bits:
		cx = originX + (x + 0.5) * pitchPx
		cy = originY + (y + 0.5) * pitchPx
		_paintDot(painter, ink, cx, cy, radius, color, shape, glow)


def _glyphBitCells(rows: Sequence[str]) -> list:
	return [(c, r) for r, row in enumerate(rows) for c, bit in enumerate(row) if bit == '1']


def drawGlyphCell(painter: QPainter, rect: QRectF, table: GlyphTable, glyph: str, style: dict, state: str,
                  upClose: bool, alpha: float = 1.0) -> None:
	"""Paint one table glyph (a letter cell) for wordclock: lit bright, ghost in the `off` colour."""
	rows = _rows(table, glyph)
	if rows is None:
		return
	shape = style.get('shape', 'round')
	fw, fh = len(rows[0]), len(rows)
	pitch = min(rect.width() / fw, rect.height() / fh)
	if pitch <= 0:
		return
	ox = rect.left() + (rect.width() - fw * pitch) / 2
	oy = rect.top() + (rect.height() - fh * pitch) / 2
	lit = state in ('lit', 'box', 'placeholder')
	colour = QColor(style.get('on' if lit else 'off', '#ffffb000'))
	if alpha < 0.999:
		colour.setAlphaF(max(0.0, min(1.0, alpha * colour.alphaF())))
	glow = float(style.get('glow', 0.0)) if lit else 0.0
	painter.save()
	painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
	ink = _ink(painter, colour)
	_paintBits(painter, ink, ox, oy, pitch, _glyphBitCells(rows), {'shape': shape, 'pitch': style.get('pitch', 0.9)},
	           colour, glow)
	painter.restore()


# -- blit cache (baked strip and unlit-dot pictures) -------------------------------------------

class _BlitCache:
	"""A small LRU of baked QImages (the unlit-dot field and a message strip) keyed by bytes."""

	def __init__(self, maxBytes: int = 12 * 1024 * 1024):
		self.maxBytes = int(maxBytes)
		self._lock = threading.Lock()
		self._images: 'OrderedDict[bytes, QImage]' = OrderedDict()
		self._bytes = 0
		self.hits = 0
		self.misses = 0
		self.builds = 0
		self.failures = 0

	@property
	def bytes(self) -> int:
		with self._lock:
			return self._bytes

	@property
	def count(self) -> int:
		with self._lock:
			return len(self._images)

	def get(self, key: bytes) -> Optional[QImage]:
		with self._lock:
			image = self._images.get(key)
			if image is None:
				self.misses += 1
				return None
			self._images.move_to_end(key)
			self.hits += 1
			return image

	def _store(self, key: bytes, image: QImage) -> None:
		size = image.width() * image.height() * 4
		with self._lock:
			if key in self._images:
				old = self._images.pop(key)
				self._bytes -= old.width() * old.height() * 4
			self._images[key] = image
			self._bytes += size
			self.builds += 1
			while self._bytes > self.maxBytes and self._images:
				_, dropped = self._images.popitem(last=False)
				self._bytes -= dropped.width() * dropped.height() * 4

	def image(self, key: bytes, width: int, height: int, draw) -> Optional[QImage]:
		image = self.get(key)
		if image is not None:
			return image
		try:
			image = renderPicture(width, height, draw)
		except Exception:  # noqa: BLE001 - a failed bake leaves the live draw to carry on
			self.failures += 1
			return None
		self._store(key, image)
		return image

	def clear(self) -> None:
		with self._lock:
			self._images.clear()
			self._bytes = 0


_blits: Optional[_BlitCache] = None
_blits_lock = threading.Lock()


def blitCache() -> _BlitCache:
	global _blits
	with _blits_lock:
		if _blits is None:
			_blits = _BlitCache()
		return _blits


# -- the kind ----------------------------------------------------------------------------------

class DotsKind(RetroKind):
	name = 'dots'
	title = 'Dot matrix / flip dots'
	DEFAULT_LOOK = {
		'mode': 'led',
		'shape': 'round',
		'pitch': 0.9,
		'on': '#ffb000',
		'off': 'auto',
		'background': '#15120d',
		'glow': 0.35,
		'wave': 0.45,
	}
	DEFAULT_FLAWS = {}
	shrinkable = False
	DEFAULT_OVERFLOW = 'scroll'
	SCROLL = True
	WHOLE = True
	DEFAULT_ALIGN = 'center'

	def table(self, layout: Optional[str] = None) -> GlyphTable:
		from ..glyphs import loadTable
		return loadTable(self.name, layout or '5x7')

	def defaultLayout(self) -> Optional[str]:
		return '5x7'

	def normalizeLook(self, raw: Any, table: Optional[GlyphTable] = None) -> dict:
		if isinstance(raw, dict):
			raw = {('on' if k is True else 'off' if k is False else k): v for k, v in raw.items()}
		look = super().normalizeLook(raw, table)
		mode = str(look.get('mode', 'led')).strip().lower()
		if mode not in _MODES:
			raise RetroError(f'dots look: mode is one of {", ".join(_MODES)}, not {look.get("mode")!r}')
		shape = str(look.get('shape', 'round')).strip().lower()
		if shape not in _SHAPES:
			raise RetroError(f'dots look: shape is one of {", ".join(_SHAPES)}, not {look.get("shape")!r}')
		if mode == 'flip' and shape != 'round':
			raise RetroError('dots look: flip dots are round discs; shape is round')
		look['mode'] = mode
		look['shape'] = shape
		look['pitch'] = _number('pitch', look.get('pitch', 0.9), 0.2, 1.0)
		look['glow'] = _number('glow', look.get('glow', 0.35), 0.0, 1.0)
		look['wave'] = _number('wave', look.get('wave', 0.45), 0.0, 3.0)
		for key in ('on', 'off', 'background'):
			value = look.get(key)
			if value is not None and not isinstance(value, str):
				raise RetroError(f'dots look: {key} is a colour, not {value!r}')
		return look

	def resolveStyle(self, look: dict, table: Optional[GlyphTable], upClose: bool) -> dict:
		return resolveDotLook(look, table, upClose)

	def validateLayout(self, layout: str) -> None:
		self.table(layout)

	def validateGridSetting(self, grid, phrase: Optional[str] = None, layout: Optional[str] = None) -> None:
		if isinstance(grid, (list, tuple)):
			raise RetroError('dots grid is {cols, rows} of dots; letter rows are kind: wordclock')
		glyphShape(self.table(layout))

	@staticmethod
	def gridOf(item) -> dict:
		grid = item._grid
		if grid is None:
			return dict(DEFAULT_GRID)
		if isinstance(grid, dict):
			return grid
		raise RetroError('dots grid is {cols, rows} of dots; letter rows are kind: wordclock')

	@staticmethod
	def scrollSpec(item) -> dict:
		spec = item._scroll if isinstance(item._scroll, dict) else {}
		return {'when': str(spec.get('when', 'overflow')), 'speed': float(spec.get('speed', DEFAULT_SCROLL_SPEED))}

	def wantsTick(self, item) -> bool:
		state = item._kindState.get('dots')
		if not state:
			return False
		return bool(state.get('scrolling')) or state.get('wave') is not None

	# -- painting -----------------------------------------------------------------------------

	def _baseImage(self, table: GlyphTable, cols: int, rows: int, pix: int, style: dict, flaws: dict,
	               upClose: bool) -> Optional[QImage]:
		mode = style['mode']
		ghost = max(0.0, min(1.0, float(flaws.get('ghost', 0.0))))
		alpha = 1.0 if mode == 'flip' else ghost
		if alpha <= 0.004:
			return None
		key = canonical('dots-base', table.id, cols, rows, pix, style['off'], style['shape'], style['pitch'],
		                round(alpha, 4), mode)
		colour = QColor(style['off'])
		colour.setAlphaF(max(0.0, min(1.0, alpha * colour.alphaF())))

		def draw(painter: QPainter, r: QRectF) -> None:
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			ink = _ink(painter, colour)
			bits = ((x, y) for y in range(rows) for x in range(cols))
			_paintBits(painter, ink, 0, 0, pix, bits, style, colour, 0.0)

		return blitCache().image(key, max(1, cols * pix), max(1, rows * pix), draw)

	def _messageImage(self, table: GlyphTable, cells: Sequence[tuple], widthDots: int, heightDots: int, pix: int,
	                  style: dict, flaws: dict, upClose: bool, mode: str, theme: str,
	                  box: bool = False) -> Optional[QImage]:
		"""The lit dots of a message block as a transparent strip picture, baked once and blitted."""
		key = canonical('dots-msg', table.id, list(cells), widthDots, heightDots, pix, style['on'], style['off'],
		                style['shape'], style['pitch'], style['glow'], style['mode'], mode, box)
		on = QColor(style['on'])
		dim = QColor(style['off'])
		glow = float(style['glow'])

		def draw(painter: QPainter, r: QRectF) -> None:
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			ink = _ink(painter, on)
			for glyph, kind, x0, y0 in cells:
				rows = _rows(table, glyph)
				if rows is None or kind == 'blank':
					continue
				if kind == 'dim':
					colour, useGlow = dim, 0.0
				else:
					colour, useGlow = on, glow
				_paintBits(painter, ink, x0 * pix, y0 * pix, pix, _glyphBitCells(rows), style, colour, useGlow)

		return blitCache().image(key, max(1, widthDots * pix), max(1, heightDots * pix), draw)

	@staticmethod
	def _layoutLines(lines: Sequence[str], table: GlyphTable, fw: int, fh: int, advance: int, lineH: int,
	                 missing: str) -> tuple:
		"""Resolve text lines to `(cells, widthDots, heightDots)`."""
		cells = []
		width = 0
		for lineNo, line in enumerate(lines):
			uses = resolveText(line, table, missing)
			y = lineNo * lineH
			for i, use in enumerate(uses):
				if use.status in ('exact', 'folded', 'approximated'):
					kind = 'lit'
				elif use.status == 'blank' or use.status == 'missing-blank':
					continue
				elif use.status == 'missing-dim':
					kind = 'dim'
				elif use.status == 'missing-box':
					kind = 'lit'
				else:
					kind = 'lit'
				glyph = use.glyph or table.boxKey
				if glyph is None:
					continue
				cells.append((glyph, kind, i * advance, y))
				width = max(width, i * advance + fw)
		height = max(fh, len(lines) * fh + max(0, len(lines) - 1) * (lineH - fh))
		return cells, width, height

	def _blockInfo(self, text: str, table: GlyphTable, cols: int, rows: int, missing: str, align: str) -> dict:
		fw, fh = glyphShape(table)
		advance, lineH = fw + 1, fh + 1
		lines = text.split('\n') if text else ['']
		cells, width, height = self._layoutLines(lines, table, fw, fh, advance, lineH, missing)
		width = min(width, cols)
		height = min(height, rows)
		if align == 'left':
			ox = 0
		elif align == 'center':
			ox = max(0, (cols - width) // 2)
		else:
			ox = max(0, cols - width)
		oy = max(0, (rows - height) // 2)
		bits = set()
		for glyph, kind, x0, y0 in cells:
			if kind != 'lit':
				continue
			rws = _rows(table, glyph)
			if not rws:
				continue
			for c, r in _glyphBitCells(rws):
				x, y = ox + x0 + c, oy + y0 + r
				if 0 <= x < cols and 0 <= y < rows:
					bits.add((x, y))
		return {'text': text, 'cells': cells, 'width': width, 'height': height, 'ox': ox, 'oy': oy, 'bits': bits,
		        'fw': fw, 'fh': fh}

	def drawDisplay(self, item, painter: QPainter, rect: QRectF, table: GlyphTable, style: dict, flaws: dict,
	                upClose: bool, mode: str, raw: Optional[str], stale: bool) -> None:
		grid = self.gridOf(item)
		cols, rows = int(grid['cols']), int(grid['rows'])
		fw, fh = glyphShape(table)
		advance, lineH = fw + 1, fh + 1
		lay = gridLayout((rect.left(), rect.top(), rect.width(), rect.height()), cols, rows, 1.0, 0.0)
		if lay.cellHeight <= 0 or lay.cellWidth <= 0:
			return
		dotPitch = lay.cellHeight
		gridLeft, gridTop, gridW, gridH = lay.left, lay.top, lay.width, lay.height
		gridRect = QRectF(gridLeft, gridTop, gridW, gridH)
		try:
			dpr = max(1.0, min(3.0, float(painter.device().devicePixelRatioF())))
		except Exception:  # noqa: BLE001
			dpr = 1.0
		pix = max(1, round(dotPitch * dpr))
		themeName = item._themeName()
		printMode = style['mode']

		# Background (cell glass) behind the whole grid.
		bg = QColor(style['background'])
		if bg.alpha():
			painter.save()
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(bg)
			radius = min(rect.width(), rect.height()) * 0.06
			painter.drawRoundedRect(rect, radius, radius)
			painter.restore()

		base = self._baseImage(table, cols, rows, pix, style, flaws, upClose)
		if base is not None:
			painter.drawImage(gridRect, base)

		state = item._kindState.get('dots')
		if state is None:
			state = item._kindState['dots'] = {'offset': 0.0, 'lastTime': None, 'wave': None, 'key': None,
			                                   'bits': None, 'block': None, 'scrolling': False}
		now = item._tickTime or time.monotonic()

		if mode == 'loading':
			placeholder = table.placeholderKey or table.boxKey
			state.update({'wave': None, 'scrolling': False, 'offset': 0.0, 'key': None, 'bits': None, 'block': None})
			if placeholder:
				cells = [(placeholder, 'lit', 0, 0)]
				image = self._messageImage(table, cells, fw, fh, pix, style, flaws, upClose, mode, themeName)
				if image is not None:
					x = gridLeft + 0 * advance * dotPitch
					y = gridTop + min(max(0, (rows - fh) // 2), rows) * dotPitch
					painter.drawImage(QRectF(x, y, fw * dotPitch, fh * dotPitch), image)
			return
		if mode == 'empty':
			state.update({'wave': None, 'scrolling': False, 'offset': 0.0, 'key': None, 'bits': None, 'block': None})
			return

		raw = '' if raw is None else str(raw)
		policy = item._effectiveOverflow()
		scroll = self.scrollSpec(item)
		capX = max(1, (cols + 1) // advance)
		capY = max(1, (rows + 1) // lineH)
		missing = item._missing
		align = item._effectiveAlign()

		# Decide the text and whether it scrolls.
		scrolling = False
		scrollWrap = 0
		if policy == 'scroll' and scroll['when'] != 'never':
			lines = raw.split('\n') if raw else ['']
			fits = len(lines) <= capY and all(len(line) <= capX for line in lines)
			if scroll['when'] == 'always' or not fits:
				scrolling = True
				message = raw.replace('\n', ' ')
				uses = resolveText(message, table, missing)
				oy = max(0, (rows - fh) // 2)
				stripCells = []
				for i, use in enumerate(uses):
					if use.status in ('exact', 'folded', 'approximated'):
						kind = 'lit'
					elif use.status == 'blank' or use.status == 'missing-blank':
						continue
					elif use.status == 'missing-dim':
						kind = 'dim'
					elif use.status == 'missing-box':
						kind = 'lit'
					else:
						kind = 'lit'
					glyph = use.glyph or table.boxKey
					if glyph is None:
						continue
					stripCells.append((glyph, kind, i * advance, oy))
				wrapChars = max(1, len(message)) + 1     # one blank character of gap between repeats
				scrollWrap = wrapChars * advance
				block = {'text': message, 'cells': stripCells, 'width': wrapChars * advance, 'height': fh, 'ox': 0,
				         'oy': oy, 'bits': set(), 'fw': fw, 'fh': fh, 'wrap': scrollWrap}
			else:
				text = raw
				block = self._blockInfo(text, table, cols, rows, missing, align)
		else:
			# Overflow handled by the shared model (`precision`, `dashes`, `shrink` refused -> dashes).
			fixed = None if item._key is not None else raw.replace('\n', ' ')
			value = item._value if item._key is not None else None
			overflow = policy if policy in ('precision', 'dashes', 'shrink') else 'precision'
			prepared = prepare(value, fixed, item._format, capX, align, overflow, missing, table=table,
			                   shrinkable=False, defaultCells=capX)
			text = prepared.text or ''
			block = self._blockInfo(text, table, cols, rows, missing, 'left')
		key = canonical(block['text'], block['ox'], block['oy'], block['width'], cols, rows, printMode,
		                scrolling, scrollWrap)

		# Scroll progress (frozen while stale).
		if scrolling:
			if not stale:
				last = state.get('lastTime')
				if last is not None:
					dt = max(0.0, min(1.0, now - last))
					state['offset'] = (float(state.get('offset', 0.0)) + scroll['speed'] * dt) % max(1, scrollWrap)
				state['lastTime'] = now
			state['wave'] = None
		else:
			state['offset'] = 0.0
			state['lastTime'] = now
		state['scrolling'] = bool(scrolling and not stale)

		# Flip wave on a static text change.
		if printMode == 'flip' and not scrolling and not stale:
			prev = state.get('block')
			if state.get('key') is not None and prev is not None and state['key'] != key and state.get('bits') is not None:
				oldBits = state['bits']
				newBits = block['bits']
				changed = oldBits ^ newBits
				if changed:
					waveSeconds = float(style['wave'])
					frameSeconds = 0.09
					lag = float(flaws.get('lag', 0.0))
					changes = []
					for x, y in sorted(changed):
						rng = cellRandom(f'{item._seedName}:dots-wave', y * cols + x)
						jitter = (rng.random() - 0.5) * waveSeconds * 0.10 * (1.0 + 2.0 * lag)
						delay = waveSeconds * (y / max(1, rows - 1)) + jitter
						oldBit = (x, y) in oldBits
						newBit = (x, y) in newBits
						changes.append((x, y, oldBit, newBit, delay))
					state['wave'] = {'start': now, 'changes': changes, 'frame': frameSeconds, 'wave': waveSeconds,
					                 'prev': prev, 'key': state['key']}
		if state.get('wave') is not None:
			wave = state['wave']
			end = wave['start'] + wave['wave'] + wave['frame'] + 0.001
			if stale or scrolling or now >= end:
				state['wave'] = None
		wave = state.get('wave')

		# Paint.
		if scrolling:
			wrapDots = max(1, scrollWrap)
			image = self._messageImage(table, block['cells'], block['width'], rows, pix, style, flaws, upClose,
			                          mode, themeName)
			offset = float(state.get('offset', 0.0))
			state['offset'] = offset
			if image is not None:
				painter.save()
				painter.setClipRect(gridRect)
				stripW = block['width'] * dotPitch
				x = gridLeft - offset * dotPitch
				painter.drawImage(QRectF(x, gridTop, stripW, gridH), image)
				while x + stripW < gridLeft + gridW:
					x += stripW
					painter.drawImage(QRectF(x, gridTop, stripW, gridH), image)
				painter.restore()
		elif wave is not None:
			prev = wave['prev']
			prevImage = self._messageImage(table, prev['cells'], prev['width'], prev['height'], pix, style, flaws,
			                               upClose, mode, themeName)
			if prevImage is not None:
				px = gridLeft + prev['ox'] * dotPitch
				py = gridTop + prev['oy'] * dotPitch
				painter.drawImage(QRectF(px, py, prev['width'] * dotPitch, prev['height'] * dotPitch), prevImage)
			on = QColor(style['on'])
			off = QColor(style['off'])
			radius = 0.5 * float(style['pitch']) * dotPitch
			glow = float(style['glow'])
			for x, y, oldBit, newBit, delay in wave['changes']:
				p = (now - wave['start'] - delay) / max(1e-6, wave['frame'])
				if p <= 0:
					continue
				slot = QRectF(gridLeft + x * dotPitch, gridTop + y * dotPitch, dotPitch, dotPitch)
				if base is not None:
					painter.drawImage(slot, base, QRectF(x * pix, y * pix, pix, pix))
				if p >= 1:
					if newBit:
						ink = _ink(painter, on)
						_paintDot(painter, ink, slot.center().x(), slot.center().y(), radius, on, 'round', glow)
					continue
				frame = min(2, int(p * 3))
				if frame == 0:
					colour, rx = (on if oldBit else off), radius
				elif frame == 1:
					colour, rx = off, max(0.5, radius * 0.16)
				else:
					colour, rx = (on if newBit else off), radius
				painter.setPen(Qt.PenStyle.NoPen)
				painter.setBrush(colour)
				painter.drawEllipse(QPointF(slot.center().x(), slot.center().y()), rx, radius)
				if frame == 2 and newBit and glow > 0:
					halo = QColor(on)
					halo.setAlphaF(max(0.0, min(1.0, glow * 0.16 * on.alphaF())))
					painter.setBrush(halo)
					hr = radius * (1.35 + 0.45 * glow)
					painter.drawEllipse(QPointF(slot.center().x(), slot.center().y()), hr, hr)
		else:
			image = self._messageImage(table, block['cells'], block['width'], block['height'], pix, style, flaws,
			                          upClose, mode, themeName)
			if image is not None:
				x = gridLeft + block['ox'] * dotPitch
				y = gridTop + block['oy'] * dotPitch
				painter.drawImage(QRectF(x, y, block['width'] * dotPitch, block['height'] * dotPitch), image)

		# Remember the current block for the next flip wave / scroll.
		if not scrolling:
			state['key'] = key
			state['bits'] = set(block['bits'])
			state['block'] = block
		else:
			state['key'] = key
			state['bits'] = None
			state['block'] = block


DOTS = DotsKind()
