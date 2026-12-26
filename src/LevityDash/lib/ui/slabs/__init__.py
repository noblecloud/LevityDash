"""Thick smoked glass slabs lit by what is drawn on them, as one picture. Qt-free.

A wall of slabs is drawn from three things: the ground behind it, the light (every lit mark on every slab, on a clear
ground) and the slabs' rectangles. The light is blurred at three reaches in linear light and falls on every slab, side
wall and gap near it, so a lit line on one slab warms the edge of the next. Text and unlit marks are not part of the
picture; the dashboard paints them over it.

`render` picks the GPU (`gpu.py`, wgpu: Metal on a Mac, any thread) and falls back to numpy (`cpu.py`, same picture).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence

import numpy as np

from .camera import Camera

__all__ = ['Camera', 'Look', 'Slab', 'render', 'backend']


@dataclass(frozen=True)
class Slab:
	"""One slab's face in picture pixels. `smoke` scales how dark (by day: how white) its body is."""
	x: float
	y: float
	w: float
	h: float
	r: float
	smoke: float = 1.0


@dataclass(frozen=True)
class Look:
	"""How the wall is seen. Lengths are in design units; `unit` is picture pixels per design unit."""
	unit: float = 1.0
	day: float = 0.0                              # 0 smoked glass at night, 1 pale glass by day
	depth: float = 56.0                           # how thick the slabs are
	lean: tuple[float, float] = (0.30, -0.27)     # flat view: how far a point slides per unit of depth (sides show at the left and bottom)
	glass: Optional[tuple[float, float, float]] = None  # the glass's own colour, sRGB 0..1; None is the neutral smoke (or white) of the design
	camera: Optional[Camera] = None               # angled view: a real camera, in design units; `lean` is not used


_engine = None
_failed = False


def backend() -> str:
	"""Which renderer the last `render` used: `gpu`, `cpu` or `none` before the first."""
	return 'none' if _engine is None and not _failed else 'cpu' if _failed else 'gpu'


def render(ground: np.ndarray, light: np.ndarray, slabs: Sequence[Slab], look: Look) -> np.ndarray:
	"""The wall as H x W x 4 uint8 RGBA (opaque). `ground` is H x W x 3 uint8 sRGB; `light` is H x W x 4 uint8, premultiplied."""
	global _engine, _failed
	if len(slabs) > 32:  # a caller's mistake: it must not count as a GPU failure
		raise ValueError(f'{len(slabs)} slabs; the wall holds at most 32')
	if not _failed:
		try:
			if _engine is None:
				from .gpu import SlabEngine
				_engine = SlabEngine()
			return _engine.render(ground, light, slabs, look)
		except Exception as error:  # noqa: BLE001 - no wgpu, no adapter, a lost device: the CPU draws the same picture
			import logging
			logging.getLogger('LevityDash').warning(f'slab wall: no GPU ({error!r}); drawing on the CPU')
			_failed, _engine = True, None
	from .cpu import render as onCpu
	return onCpu(ground, light, slabs, look)
