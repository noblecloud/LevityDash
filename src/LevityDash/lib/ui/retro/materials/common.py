"""Shared numpy tools for segment materials: colour, padding, paper glass and layer helpers.

Every material module exports:

- `REACH`: `(left, top, right, bottom)` shares of the cell height that its glow may reach past the
  cell, like a text look's `REACH`;
- `SETTINGS`: `{name: (default, lowest, highest, description)}`, like a text look's `SETTINGS`
  (a colour's low/high are `''`; a bool's are `False`/`True`);
- `render(lit, unlit, px, **settings)`: `(lit_picture, ghost_picture)`, the two premultiplied RGBA
  overlays for one glyph at a cell `px` pixels tall (lit segments, and the unlit ghost segments);
- `paper(px, **settings)`: the glass/ground picture under them, same size.

All three pictures are padded by `REACH`; the cell's own rectangle sits at the padding offset. A
kind draws `paper` first, then `ghost` (faintly behind lit segments, fully for an empty display),
then `lit`. Numpy and scipy only, no Qt: a material is made on the atlas worker and cached by its
picture key.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional

import numpy as np

from LevityDash.lib.ui.textlooks import lazyModule, over, smoothstep, noise
from LevityDash.lib.ui.textlooks import neon

nd = lazyModule('scipy.ndimage')

__all__ = [
	'MaterialError', 'Frame', 'frame', 'place', 'padding', 'rounded_mask', 'parse_colour',
	'merge_settings', 'validate', 'paper_picture', 'srgb_layer', 'over', 'smoothstep', 'noise',
	'bloom', 'segment_field', 'dot_grid', 'hex_linear', 'colour_linear', 'core_uv',
	'glass_streak', 'vignette', 'blend_linear',
]

_WHITE = np.array([1.0, 1.0, 1.0], np.float32)


class MaterialError(ValueError):
	"""A material name, setting or colour the item cannot use."""


def hex_linear(spec: str) -> tuple:
	"""`#rgb`, `#rrggbb` or `#aarrggbb` as (linear RGB, alpha); `none`/`transparent` is clear."""
	if not isinstance(spec, str):
		raise MaterialError(f'a colour is a hex string such as #7fffd4, not {spec!r}')
	text = spec.strip().lower()
	if text in ('none', 'transparent'):
		return np.zeros(3, np.float32), 0.0
	if text.startswith('#'):
		text = text[1:]
	if len(text) == 3:
		text = ''.join(c * 2 for c in text)
	alpha = 1.0
	if len(text) == 8:
		alpha = int(text[:2], 16) / 255.0
		text = text[2:]
	if len(text) != 6 or any(c not in '0123456789abcdef' for c in text):
		raise MaterialError(f'a colour is a hex string such as #7fffd4, not {spec!r}')
	rgb = np.array([int(text[i:i + 2], 16) / 255.0 for i in (0, 2, 4)], np.float32)
	return neon._linear(rgb), alpha


def colour_linear(spec: str):
	"""A colour setting as linear RGB (alpha ignored: the geometry is the alpha)."""
	rgb, _ = hex_linear(spec)
	return rgb


def parse_colour(spec: str, fallback: str = '#ffffff') -> np.ndarray:
	try:
		return colour_linear(spec)
	except MaterialError:
		return colour_linear(fallback)


def srgb_layer(colour_lin, alpha) -> np.ndarray:
	"""A premultiplied RGBA layer from a linear colour (3,) or (H, W, 3) and coverage (H, W)."""
	alpha = np.clip(np.asarray(alpha, np.float32), 0.0, 1.0)
	colour_lin = np.asarray(colour_lin, np.float32)
	if colour_lin.ndim == 1:
		srgb = neon._srgb(colour_lin)
		rgb = srgb[None, None, :] * alpha[..., None]
	else:
		rgb = neon._srgb(colour_lin) * alpha[..., None]
	return np.concatenate([rgb, alpha[..., None]], axis=-1).astype(np.float32)


def blend_linear(a, b, t):
	"""Linear blends of colours or arrays: `a` at t=0 to `b` at t=1."""
	return a + (b - a) * t


def padding(reach, px: float) -> tuple:
	return tuple(max(0, int(round(float(r) * float(px)))) for r in reach)


@dataclass
class Frame:
	"""A padded canvas for one cell: the lit/unlit masks sit at `box` inside the full picture."""
	lit_p: np.ndarray
	unlit_p: np.ndarray
	px: float
	pad: tuple
	shape: tuple
	box: tuple
	h: int
	w: int

	def core(self, array):
		x0, y0, x1, y1 = self.box
		return array[y0:y1, x0:x1]

	def blank(self) -> np.ndarray:
		return np.zeros((*self.shape, 4), np.float32)


def frame(lit, unlit, px: float, reach) -> Frame:
	lit = np.clip(np.asarray(lit, np.float32), 0.0, 1.0)
	unlit = np.clip(np.asarray(unlit, np.float32), 0.0, 1.0)
	if lit.ndim != 2 or lit.shape != unlit.shape:
		raise MaterialError(f'lit and unlit masks are 2D arrays of the same shape, not {lit.shape} and {unlit.shape}')
	h, w = lit.shape
	pl, pt, pr, pb = padding(reach, px)
	H, W = h + pt + pb, w + pl + pr
	lit_p, unlit_p = np.zeros((H, W), np.float32), np.zeros((H, W), np.float32)
	lit_p[pt:pt + h, pl:pl + w] = lit
	unlit_p[pt:pt + h, pl:pl + w] = unlit
	return Frame(lit_p, unlit_p, float(px), (pl, pt, pr, pb), (H, W), (pl, pt, pl + w, pt + h), h, w)


def place(core: np.ndarray, fr: Frame) -> np.ndarray:
	"""A core-sized RGBA array (or mask) placed in a transparent padded picture."""
	core = np.asarray(core, np.float32)
	channels = () if core.ndim == 2 else (4,)
	out = np.zeros((*fr.shape, *channels), np.float32)
	x0, y0, x1, y1 = fr.box
	out[y0:y1, x0:x1] = core
	return out


def rounded_mask(h: int, w: int, radius: float) -> np.ndarray:
	"""Coverage 0-1 of a rounded rectangle filling an `h` x `w` cell."""
	radius = max(0.0, min(float(radius), min(h, w) / 2.0))
	yy, xx = np.mgrid[0:h, 0:w].astype(np.float32) + 0.5
	halfW, halfH = w / 2.0, h / 2.0
	qx = np.abs(xx - halfW) - (halfW - radius)
	qy = np.abs(yy - halfH) - (halfH - radius)
	sd = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0)) + np.minimum(np.maximum(qx, qy), 0) - radius
	return np.clip(0.5 - sd, 0.0, 1.0).astype(np.float32)


def paper_picture(fr: Frame, colour_lin, alpha: float = 1.0, radius_share: float = 0.09,
                  gradient: Optional[np.ndarray] = None) -> np.ndarray:
	"""The cell's glass/ground as a padded premultiplied picture (core only; padding is clear)."""
	cov = rounded_mask(fr.h, fr.w, min(fr.h, fr.w) * radius_share) * np.clip(float(alpha), 0.0, 1.0)
	colour_lin = np.asarray(colour_lin, np.float32)
	if gradient is not None:
		colour_lin = colour_lin[None, None, :] * np.asarray(gradient, np.float32)[..., None]
	core = srgb_layer(colour_lin, cov)
	return place(core, fr)


def bloom(alpha, reach_px, strength=1.0, soften: float = 0.30):
	"""`neon.bloom`, the tube halo's falloff, reused for a flat bar's glow (never copied)."""
	return neon.bloom(alpha, reach_px, strength=strength, soften=soften)


def core_uv(fr: Frame):
	"""Two `(fr.h, fr.w)` grids in -1..1 over the cell: (u across, v down)."""
	yy, xx = np.mgrid[0:fr.h, 0:fr.w].astype(np.float32)
	u = (xx + 0.5) / max(fr.w, 1) * 2.0 - 1.0
	v = (yy + 0.5) / max(fr.h, 1) * 2.0 - 1.0
	return u, v


def glass_streak(fr: Frame, strength: float = 0.12, colour: Optional[str] = None,
                 centre: float = -0.28, width: float = 0.16) -> np.ndarray:
	"""A soft diagonal reflection across the cell glass, as a padded premultiplied layer."""
	strength = max(0.0, min(1.0, float(strength)))
	if strength <= 0:
		return np.zeros((*fr.shape, 4), np.float32)
	u, v = core_uv(fr)
	diag = 0.55 * u + 0.85 * v
	band = np.exp(-((diag - centre) / max(width, 1e-3)) ** 2)
	edge = np.clip(1.0 - np.abs(diag - centre) / 0.75, 0.0, 1.0)
	alpha = (band * edge * strength * 0.34 * rounded_mask(fr.h, fr.w, min(fr.h, fr.w) * 0.09)).astype(np.float32)
	return place(srgb_layer(colour_linear(colour or '#ffffff'), alpha), fr)


def vignette(fr: Frame, amount: float = 0.18) -> np.ndarray:
	"""A multiplicative 0..1 brightness field, darker toward the cell's edges."""
	u, v = core_uv(fr)
	r2 = np.clip(u * u + v * v, 0.0, 2.0) / 2.0
	return np.clip(1.0 - float(amount) * r2, 0.0, 1.0).astype(np.float32)


def segment_field(mask: np.ndarray, amount: float, seed: int = 1) -> np.ndarray:
	"""Per-segment brightness: each connected lit segment gets its own stable multiplier."""
	mask = np.asarray(mask, np.float32)
	amount = max(0.0, min(1.0, float(amount)))
	if amount <= 0:
		return np.ones_like(mask)
	labels, count = nd.label(mask > 0.35)
	if count <= 1:
		return np.ones_like(mask)
	rng = np.random.default_rng(seed)
	levels = 1.0 - amount * (0.15 + 0.85 * rng.random(int(count)))
	out = np.ones_like(mask)
	for index in range(1, int(count) + 1):
		out[labels == index] = levels[index - 1]
	return out


def dot_grid(h: int, w: int, spacing: float, radius: float, offset=(0.0, 0.0)) -> np.ndarray:
	"""Coverage of a grid of round dots, for dots-in-a-bar and bubble LED digits."""
	spacing = max(2.0, float(spacing))
	radius = max(0.25, float(radius))
	yy, xx = np.mgrid[0:h, 0:w].astype(np.float32) + 0.5
	xx = xx - offset[0]
	yy = yy - offset[1]
	cx = (xx % spacing) - spacing / 2.0
	cy = (yy % spacing) - spacing / 2.0
	d = np.hypot(cx, cy)
	cov = np.clip(radius + 0.5 - d, 0.0, 1.0)
	return cov.astype(np.float32)


def merge_settings(settings: Mapping[str, tuple], raw: Optional[Mapping[str, Any]]) -> dict:
	out = {name: spec[0] for name, spec in settings.items()}
	if raw:
		for name, value in raw.items():
			if name in settings:
				out[name] = value
	return out


def validate(name: str, key: str, value, spec, colour_resolver=None):
	"""Check one material setting against its `(default, low, high, description)` spec."""
	default, low, high, _ = spec
	if isinstance(default, bool):
		if not isinstance(value, bool):
			raise MaterialError(f'{name} material: {key} is true or false, not {value!r}')
		return value
	if isinstance(default, (int, float)) and not isinstance(default, bool):
		if isinstance(value, bool) or not isinstance(value, (int, float)):
			raise MaterialError(f'{name} material: {key} is a number from {low:g} to {high:g}, not {value!r}')
		value = float(value)
		if not low <= value <= high:
			raise MaterialError(f'{name} material: {key} is from {low:g} to {high:g}, not {value!r}')
		return value
	if not isinstance(value, str):
		raise MaterialError(f'{name} material: {key} is a colour string, not {value!r}')
	text = value.strip()
	if text.lower() in ('none', 'transparent') or text.startswith('#'):
		hex_linear(text)
		return text
	if callable(colour_resolver):
		try:
			resolved = colour_resolver(text)
		except Exception as error:  # noqa: BLE001 - a bad colour names the setting
			raise MaterialError(f'{name} material: {key} colour {value!r} is not known: {error}') from None
		if resolved is None:
			raise MaterialError(f'{name} material: {key} colour {value!r} is not known')
		hex_linear(resolved)
		return resolved
	raise MaterialError(f'{name} material: {key} is a hex colour or a theme token, not {value!r}')
