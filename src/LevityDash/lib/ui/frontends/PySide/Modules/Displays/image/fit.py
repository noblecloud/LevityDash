"""How an `image` item's picture sits in its box, and which source strings are URLs, paths or keys.

No Qt: the arithmetic is shared with task 54 (pins on a picture) and tested on its own.

- `cover` fills the box and crops the rest; `focus: [x, y]` (0..1 of the picture) is the point the crop
  keeps in frame, placed at the `align` position in the box (default: centre).
- `contain` shows all of the picture, aligned in the box with bars around it.
- `fill` stretches the picture over the box.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Optional, Sequence
from urllib.parse import urlsplit, urlunsplit

__all__ = [
	'FITS', 'TINTS', 'ALIGNMENTS', 'IMAGE_SUFFIXES', 'Fit', 'fitGeometry', 'parseFit', 'parseTint',
	'parseAlign', 'parseFocus', 'parseRadius', 'isLiteralSource', 'isRemote', 'redactUrl', 'displaySource',
	'remap', 'keyCredit',
]

FITS = ('cover', 'contain', 'fill')
TINTS = ('none', 'mono', 'duotone')
IMAGE_SUFFIXES = ('.png', '.jpg', '.jpeg', '.svg', '.webp', '.gif', '.bmp', '.avif', '.tif', '.tiff')

#: name -> (horizontal share, vertical share), 0 is left/top and 1 is right/bottom.
ALIGNMENTS = {
	'center': (0.5, 0.5),
	'top': (0.5, 0.0),
	'bottom': (0.5, 1.0),
	'left': (0.0, 0.5),
	'right': (1.0, 0.5),
	'top-left': (0.0, 0.0),
	'top-right': (1.0, 0.0),
	'bottom-left': (0.0, 1.0),
	'bottom-right': (1.0, 1.0),
}


@dataclass(frozen=True)
class Fit:
	"""Where the picture's box goes and which part of the picture fills it.

	`dest` is `(x, y, w, h)` in the box's own coordinates; `source` is `(x, y, w, h)` as 0..1 shares
	of the picture. For `cover` and `fill` `dest` is the whole box; `contain` centres or aligns a
	smaller rectangle in it. A pin at share `(px, py)` of the picture sits at
	`dest.x + dest.w * (px - source.x) / source.w`, likewise vertically: `toBox` does that sum, in
	the same units as the box passed to `fitGeometry` (pixels when it is pixels).
	"""

	dest: tuple[float, float, float, float]
	source: tuple[float, float, float, float]
	fit: str

	def toBox(self, px: float, py: float) -> tuple[float, float]:
		"""A point as a 0..1 share of the picture, in box coordinates (what task 54's pins need)."""
		dx, dy, dw, dh = self.dest
		sx, sy, sw, sh = self.source
		return dx + dw*(px - sx)/sw, dy + dh*(py - sy)/sh


def _align(value) -> tuple[float, float]:
	if value is None:
		return ALIGNMENTS['center']
	text = str(value).strip().lower().replace('_', '-').replace(' ', '-')
	if text == 'centre':
		text = 'center'
	if text not in ALIGNMENTS:
		raise ValueError(f'align is one of {", ".join(ALIGNMENTS)}, not {value!r}')
	return ALIGNMENTS[text]


def parseFit(value) -> str:
	if value is None:
		return 'cover'
	text = str(value).strip().lower()
	if text not in FITS:
		raise ValueError(f'fit is one of {", ".join(FITS)}, not {value!r}')
	return text


def parseTint(value) -> str:
	if value is None or value is False:
		return 'none'
	text = str(value).strip().lower()
	if text in ('', 'off', 'false'):
		text = 'none'
	if text not in TINTS:
		raise ValueError(f'tint is one of {", ".join(TINTS)}, not {value!r}')
	return text


def parseAlign(value) -> str:
	if value is None:
		return 'center'
	text = str(value).strip().lower().replace('_', '-').replace(' ', '-')
	if text == 'centre':
		text = 'center'
	if text not in ALIGNMENTS:
		raise ValueError(f'align is one of {", ".join(ALIGNMENTS)}, not {value!r}')
	return text


def parseFocus(value) -> Optional[tuple[float, float]]:
	"""`[x, y]` or `{x, y}` as 0..1 shares of the picture; None keeps the centre."""
	if value is None or value is False:
		return None
	if isinstance(value, dict):
		if set(value) != {'x', 'y'}:
			raise ValueError(f'focus takes x and y, not {", ".join(sorted(map(str, value)))}')
		x, y = value['x'], value['y']
	elif isinstance(value, (list, tuple)) and len(value) == 2:
		x, y = value
	else:
		raise ValueError(f'focus is [x, y] as shares from 0 to 1, not {value!r}')
	try:
		x, y = float(x), float(y)
	except (TypeError, ValueError):
		raise ValueError(f'focus is [x, y] as shares from 0 to 1, not {value!r}') from None
	if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
		raise ValueError(f'focus is [x, y] as shares from 0 to 1, not {value!r}')
	return x, y


def parseRadius(value) -> Optional[str | float]:
	"""`None`, a number of pixels, or a share of the shorter side such as `6%` (up to 50%)."""
	if value is None or value is False:
		return None
	if isinstance(value, (int, float)) and not isinstance(value, bool):
		if value < 0:
			raise ValueError(f'radius cannot be negative, not {value!r}')
		return float(value)
	text = str(value).strip()
	try:
		if text.endswith('%'):
			share = float(text[:-1])
			if 0 <= share <= 50:
				return text
		else:
			if text.endswith('px'):
				text = text[:-2]
			number = float(text)
			if number >= 0:
				return number
	except ValueError:
		pass
	raise ValueError(f'radius {value!r} must be pixels or a share such as 6%')


def fitGeometry(source_w: float, source_h: float, box_w: float, box_h: float, fit: str = 'cover',
                align: str = 'center', focus: Optional[Sequence[float]] = None) -> Fit:
	"""The destination rectangle and the source crop for a picture in a box."""
	if source_w <= 0 or source_h <= 0:
		raise ValueError('a picture has a width and height above 0')
	if box_w <= 0 or box_h <= 0:
		return Fit((0.0, 0.0, 0.0, 0.0), (0.0, 0.0, 1.0, 1.0), fit)
	fit = parseFit(fit)
	ax, ay = _align(align)
	sw, sh = float(source_w), float(source_h)
	bw, bh = float(box_w), float(box_h)
	if focus is not None:
		fx, fy = float(focus[0]), float(focus[1])
	else:
		fx, fy = ax, ay
	match fit:
		case 'cover':
			source_aspect, box_aspect = sw/sh, bw/bh
			if source_aspect > box_aspect:
				crop_w, crop_h = box_aspect/source_aspect, 1.0
			else:
				crop_w, crop_h = 1.0, source_aspect/box_aspect
			crop_x = min(max(fx - crop_w*ax, 0.0), max(0.0, 1.0 - crop_w))
			crop_y = min(max(fy - crop_h*ay, 0.0), max(0.0, 1.0 - crop_h))
			return Fit((0.0, 0.0, bw, bh), (crop_x, crop_y, crop_w, crop_h), fit)
		case 'contain':
			scale = min(bw/sw, bh/sh)
			dw, dh = sw*scale, sh*scale
			dx, dy = (bw - dw)*ax, (bh - dh)*ay
			return Fit((dx, dy, dw, dh), (0.0, 0.0, 1.0, 1.0), fit)
		case _:  # fill
			return Fit((0.0, 0.0, bw, bh), (0.0, 0.0, 1.0, 1.0), fit)


def isRemote(value: str) -> bool:
	"""An http(s) URL. `file://` is a local path, not remote."""
	return value.strip().lower().startswith(('http://', 'https://'))


def isLiteralSource(value: str) -> bool:
	"""True when `source:` names a URL or a file directly rather than a key to read one from."""
	text = str(value).strip()
	lower = text.lower()
	if lower.startswith(('http://', 'https://', 'file://')):
		return True
	if '/' in text or '\\' in text or text.startswith(('.', '~')):
		return True
	return lower.endswith(IMAGE_SUFFIXES)


_SCHEME = re.compile(r'^([A-Za-z][A-Za-z0-9+.-]*):')


def redactUrl(value: str) -> str:
	"""A URL with credentials, query and fragment removed, for logs; a path is returned as written."""
	text = str(value).strip()
	if not (isRemote(text) or '://' in text or _SCHEME.match(text) and not text.startswith('/')):
		return text
	try:
		parts = urlsplit(text)
		if parts.scheme.lower() == 'data':
			return 'data:<omitted>'
		host = parts.hostname or ''
		if parts.port:
			host = f'{host}:{parts.port}'
		if parts.netloc or parts.path:
			return urlunsplit((parts.scheme, host, parts.path or '/', '', ''))
	except ValueError:
		pass
	match = _SCHEME.match(text)
	return f'{match.group(1)}:<omitted>' if match else '<image URL>'


def displaySource(value: str) -> str:
	"""What an error tile names: a local path as written, or only the path of a URL (never its query)."""
	text = str(value).strip()
	lower = text.lower()
	if isRemote(text) or lower.startswith('file://') or '://' in text:
		try:
			parts = urlsplit(text)
			if parts.scheme.lower() == 'data':
				return 'data'
			if lower.startswith('file://'):
				return parts.path or text
			return parts.path or '/'
		except ValueError:
			return '/'
	if _SCHEME.match(text) and not text.startswith('/'):
		return f'{_SCHEME.match(text).group(1)}:<omitted>'
	return text


def keyCredit(key: str) -> Optional[str]:
	"""`<key>.credit`, keeping a `#device` suffix at the end (`a.b#one` -> `a.b.credit#one`)."""
	text = str(key).strip()
	if not text or any(token in text for token in ' +-*/()<>!,'):
		return None
	base, hash_, device = text.partition('#')
	credit = f'{base}.credit'
	if hash_:
		credit = f'{credit}{hash_}{device}'
	return credit


def remap(array, stops):
	"""Luminance of an RGBA array through `(share, (r, g, b))` colour stops, keeping alpha."""
	import numpy as np

	pixels = np.asarray(array)
	if pixels.ndim != 3 or pixels.shape[2] != 4:
		return pixels
	rgb = pixels[..., :3].astype(np.float32)
	luma = (0.2126*rgb[..., 0] + 0.7152*rgb[..., 1] + 0.0722*rgb[..., 2]) / 255.0
	stops = sorted(((float(position), tuple(int(c) for c in colour)) for position, colour in stops), key=lambda s: s[0])
	if not stops:
		return pixels
	out = pixels.copy()
	positions = np.array([position for position, _ in stops], dtype=np.float32)
	colours = np.array([colour for _, colour in stops], dtype=np.float32)
	for channel, index in enumerate((0, 1, 2)):
		out[..., index] = np.clip(np.interp(luma, positions, colours[:, index]), 0, 255).astype(np.uint8)
	return out
