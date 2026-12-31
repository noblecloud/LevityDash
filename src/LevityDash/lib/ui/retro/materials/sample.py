"""A 16-segment sample for checking and drawing the materials without the segments kind (task 68).

Only a sample: the segment shapes and a handful of digit glyphs, shared by the tests, the contact
sheet (`devtools/render_retro_materials.py`) and the docs pictures. It is not a retro kind and has
no glyph table; task 68's `segments` kind will own the real 7/9/14/16-segment layouts.
"""
from __future__ import annotations

import numpy as np

#: 16 segments in a cell's normalized coordinates (x right, y down, 0..1): the outer six, the split
#: middle two, the four diagonals, upper/lower centre verticals, an inner top bar and the point.
SEGMENTS = {
	'a': ((0.16, 0.10), (0.84, 0.10)),
	'b': ((0.90, 0.15), (0.90, 0.45)),
	'c': ((0.90, 0.55), (0.90, 0.85)),
	'd': ((0.16, 0.90), (0.84, 0.90)),
	'e': ((0.10, 0.55), (0.10, 0.85)),
	'f': ((0.10, 0.15), (0.10, 0.45)),
	'g1': ((0.16, 0.50), (0.52, 0.50)),
	'g2': ((0.48, 0.50), (0.84, 0.50)),
	'h': ((0.50, 0.16), (0.50, 0.44)),
	'i': ((0.18, 0.16), (0.38, 0.34)),
	'j': ((0.82, 0.16), (0.62, 0.34)),
	'k': ((0.18, 0.84), (0.38, 0.66)),
	'l': ((0.82, 0.84), (0.62, 0.66)),
	'm': ((0.50, 0.56), (0.50, 0.84)),
	'n': ((0.34, 0.30), (0.66, 0.30)),
	'p': ((0.86, 0.94), (0.86, 0.945)),
}

#: Simple digit glyphs in the sample's 16 segments (for the "16" sample and tests).
GLYPHS = {
	'0': ('a', 'b', 'c', 'd', 'e', 'f'),
	'1': ('b', 'c'),
	'2': ('a', 'b', 'g1', 'g2', 'e', 'd'),
	'3': ('a', 'b', 'c', 'd', 'g1', 'g2'),
	'4': ('f', 'g1', 'g2', 'b', 'c'),
	'5': ('a', 'f', 'g1', 'g2', 'c', 'd'),
	'6': ('a', 'f', 'e', 'd', 'c', 'g1', 'g2'),
	'7': ('a', 'b', 'c'),
	'8': ('a', 'b', 'c', 'd', 'e', 'f', 'g1', 'g2'),
	'9': ('a', 'b', 'c', 'd', 'f', 'g1', 'g2'),
}

THICKNESS = 0.13  # share of the cell height: a bar's full width


def segmentMask(segment: str, width: int, height: int) -> np.ndarray:
	"""Coverage 0-1 of one named segment in a `width` x `height` cell."""
	(x1, y1), (x2, y2) = SEGMENTS[segment]
	ax, ay, bx, by = x1 * width, y1 * height, x2 * width, y2 * height
	yy, xx = np.mgrid[0:height, 0:width].astype(np.float32) + 0.5
	dx, dy = bx - ax, by - ay
	denom = dx * dx + dy * dy
	if denom < 1e-9:
		t = np.zeros_like(xx)
	else:
		t = np.clip(((xx - ax) * dx + (yy - ay) * dy) / denom, 0.0, 1.0)
	px, py = ax + t * dx, ay + t * dy
	d = np.hypot(xx - px, yy - py)
	radius = THICKNESS * float(height) * 0.5
	return np.clip(radius + 0.5 - d, 0.0, 1.0).astype(np.float32)


def allMask(width: int, height: int) -> np.ndarray:
	"""The full set of 16 segment bars (the cell's possible segments, for the ghost)."""
	out = np.zeros((height, width), np.float32)
	for name in SEGMENTS:
		out = np.maximum(out, segmentMask(name, width, height))
	return out


def glyphMask(char: str, width: int, height: int) -> np.ndarray:
	"""The lit coverage of a digit in the 16-segment sample; space is blank."""
	out = np.zeros((height, width), np.float32)
	for name in GLYPHS.get(str(char).upper(), ()):
		out = np.maximum(out, segmentMask(name, width, height))
	return out


def masks(char: str, width: int, height: int) -> tuple:
	"""`(lit mask, unlit mask)` for one character: lit bars and the cell's other bars."""
	lit = glyphMask(char, width, height)
	unlit = np.clip(allMask(width, height) - lit, 0.0, 1.0)
	return lit, unlit


def textMasks(text: str, width: int, height: int) -> list:
	"""A list of `(lit, unlit)` pairs, one per character of `text`."""
	return [masks(ch, width, height) for ch in str(text)]
