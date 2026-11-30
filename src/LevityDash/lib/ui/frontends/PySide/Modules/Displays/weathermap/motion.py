"""In-between radar pictures, so the loop moves rain instead of jumping it 10 minutes at a time. Qt-free, numpy only.

Radar pictures come 10 minutes apart. `inBetween` makes the pictures between two of them:

- `fade` blends the first into the second. Cheap, but a storm fades out where it was and in where it is.
- `flow` first works out how the rain moved (`estimateFlow`: block matching on a coarse copy, a few ms), then
  slides both pictures part of the way along that motion and blends them. Rain that appears or dies between
  the two still fades, since motion cannot make it.

The work is done once per pair, on a worker, and kept as one byte a pixel (`round(strength*255)`, the index the
colour table uses), so playing the loop only draws stored pictures. Everything here works on echo strength,
0 to 1, the way `palette.rainviewerIntensity` stores a tile, never on colours.
"""
from __future__ import annotations

from typing import Optional, Sequence

import numpy as np

__all__ = ['MODES', 'mosaic', 'estimateFlow', 'tween', 'inBetween', 'toBytes']

MODES = ('off', 'fade', 'flow')

#: A block with less rain than this (mean strength) in both pictures says nothing about motion.
_RAIN = 0.02


def mosaic(tiles: Sequence[tuple[int, int, np.ndarray]], tile: int) -> tuple[np.ndarray, tuple[int, int]]:
	"""Tiles, each `(column, row, strength)` on a common grid, as one array, and the `(column, row)` at its top left.

	A missing tile is left at 0 (no rain), so a gap never stops the loop.
	"""
	columns = [c for c, _, _ in tiles]
	rows = [r for _, r, _ in tiles]
	c0, r0 = min(columns), min(rows)
	out = np.zeros(((max(rows) - r0 + 1)*tile, (max(columns) - c0 + 1)*tile), dtype=np.float32)
	for c, r, values in tiles:
		values = np.asarray(values, dtype=np.float32)
		if values.shape != (tile, tile):
			values = _resize(values, tile, tile)
		out[(r - r0)*tile:(r - r0 + 1)*tile, (c - c0)*tile:(c - c0 + 1)*tile] = values
	return out, (c0, r0)


def _pool(values: np.ndarray, factor: int) -> np.ndarray:
	"""Mean of each `factor` x `factor` square (the edge that does not fill one is dropped)."""
	h, w = values.shape[0]//factor, values.shape[1]//factor
	return values[:h*factor, :w*factor].reshape(h, factor, w, factor).mean(axis=(1, 3))


def _resize(values: np.ndarray, h: int, w: int) -> np.ndarray:
	"""Bilinear resize, sample centres aligned (what a picture scaled to fit would show)."""
	sh, sw = values.shape
	ys = np.clip((np.arange(h) + 0.5)*sh/h - 0.5, 0, sh - 1)
	xs = np.clip((np.arange(w) + 0.5)*sw/w - 0.5, 0, sw - 1)
	y0, x0 = np.floor(ys).astype(np.intp), np.floor(xs).astype(np.intp)
	y1, x1 = np.minimum(y0 + 1, sh - 1), np.minimum(x0 + 1, sw - 1)
	fy, fx = (ys - y0)[:, None], (xs - x0)[None, :]
	top = values[y0][:, x0]*(1 - fx) + values[y0][:, x1]*fx
	bottom = values[y1][:, x0]*(1 - fx) + values[y1][:, x1]*fx
	return (top*(1 - fy) + bottom*fy).astype(np.float32)


def estimateFlow(a: np.ndarray, b: np.ndarray, scale: int = 4, block: int = 8, reach: int = 6) -> np.ndarray:
	"""How the rain moved from `a` to `b`: `(h, w, 2)` pixels `(dy, dx)` per pixel of `a`, so `a[p] ~ b[p + v]`.

	Block matching on a copy shrunk `scale` times: each `block` x `block` square of it is compared with `b` moved
	up to `reach` squares each way (so up to `scale*reach` pixels, about 25 km in 10 minutes at the radar's zoom),
	and takes the move that matches best, with a small preference for less motion. Squares with no rain in either
	picture take the median of the rest, and the field is smoothed, since a front moves as one.
	"""
	a = np.asarray(a, dtype=np.float32)
	b = np.asarray(b, dtype=np.float32)
	h, w = a.shape
	A, B = _pool(a, scale), _pool(b, scale)
	gh, gw = A.shape[0]//block, A.shape[1]//block
	if gh == 0 or gw == 0:
		return np.zeros((h, w, 2), dtype=np.float32)
	A = A[:gh*block, :gw*block]
	padded = np.pad(B, reach)
	best = np.full((gh, gw), np.inf, dtype=np.float32)
	move = np.zeros((gh, gw, 2), dtype=np.float32)
	for dy in range(-reach, reach + 1):
		for dx in range(-reach, reach + 1):
			moved = padded[reach + dy:reach + dy + gh*block, reach + dx:reach + dx + gw*block]
			cost = np.abs(A - moved).reshape(gh, block, gw, block).sum(axis=(1, 3))
			cost += 0.002*block*block*float(np.hypot(dy, dx))  # equal fits: the smaller move
			better = cost < best
			best[better] = cost[better]
			move[better] = (dy, dx)
	rain = np.maximum(_pool(A, block), _pool(B[:gh*block, :gw*block], block)) >= _RAIN
	if not rain.any():
		return np.zeros((h, w, 2), dtype=np.float32)
	fill = np.median(move[rain], axis=0)
	move[~rain] = fill
	# a 3x3 mean, weighted towards blocks that saw rain
	weight = np.where(rain, 1.0, 0.25).astype(np.float32)
	smooth = np.zeros_like(move)
	total = np.zeros((gh, gw), dtype=np.float32)
	pm, pw = np.pad(move*weight[..., None], ((1, 1), (1, 1), (0, 0)), mode='edge'), np.pad(weight, 1, mode='edge')
	for y in range(3):
		for x in range(3):
			smooth += pm[y:y + gh, x:x + gw]
			total += pw[y:y + gh, x:x + gw]
	smooth /= total[..., None]
	smooth *= scale
	return np.stack([_resize(smooth[..., 0], h, w), _resize(smooth[..., 1], h, w)], axis=-1)


def _sample(padded: np.ndarray, ys: np.ndarray, xs: np.ndarray) -> np.ndarray:
	"""A picture padded by one pixel of no rain (`np.pad(values, 1)`), read at fractional positions of the
	unpadded one, bilinear; outside the picture is no rain."""
	h, w = padded.shape[0] - 2, padded.shape[1] - 2
	ys = np.clip(ys + 1, 0, h + 0.999)
	xs = np.clip(xs + 1, 0, w + 0.999)
	y0, x0 = ys.astype(np.int32), xs.astype(np.int32)
	fy, fx = ys - y0, xs - x0
	flat = padded.ravel()
	stride = padded.shape[1]
	i = y0*stride + x0  # y0 <= h and x0 <= w, so the +1 neighbours stay inside the padding
	top = flat.take(i)*(1 - fx) + flat.take(i + 1)*fx
	bottom = flat.take(i + stride)*(1 - fx) + flat.take(i + stride + 1)*fx
	return top*(1 - fy) + bottom*fy


def tween(a: np.ndarray, b: np.ndarray, flow: Optional[np.ndarray], t: float, _grid=None) -> np.ndarray:
	"""The picture a share `t` of the way from `a` to `b`: both moved along `flow` to time `t` and blended.
	No flow is a plain crossfade."""
	if flow is None:
		return (1 - t)*a + t*b
	py, px, pa, pb = _grid or _prepare(a, b)
	vy, vx = flow[..., 0], flow[..., 1]
	early = _sample(pa, py - t*vy, px - t*vx)
	late = _sample(pb, py + (1 - t)*vy, px + (1 - t)*vx)
	return (1 - t)*early + t*late


def _prepare(a: np.ndarray, b: np.ndarray):
	"""What every `tween` of one pair shares: the pixel grid and both pictures padded."""
	h, w = a.shape
	py, px = np.mgrid[0:h, 0:w].astype(np.float32)
	return py, px, np.pad(a, 1), np.pad(b, 1)


def toBytes(values: np.ndarray) -> np.ndarray:
	"""Strength 0..1 as the colour table's index, one byte a pixel (what `palette.colorize` would pick)."""
	return np.clip(np.asarray(values)*255.0 + 0.5, 0, 255).astype(np.uint8)


def inBetween(a: np.ndarray, b: np.ndarray, steps: int, mode: str = 'flow') -> list[np.ndarray]:
	"""`steps` pictures evenly between `a` and `b` (neither end included), each as `toBytes`."""
	if steps <= 0 or mode == 'off':
		return []
	a = np.asarray(a, dtype=np.float32)
	b = np.asarray(b, dtype=np.float32)
	flow = estimateFlow(a, b) if mode == 'flow' else None
	grid = _prepare(a, b) if flow is not None else None
	return [toBytes(tween(a, b, flow, i/(steps + 1), grid)) for i in range(1, steps + 1)]
