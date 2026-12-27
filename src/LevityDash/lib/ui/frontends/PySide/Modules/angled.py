"""The angled view as Qt sees it: a `slabs.Camera` as the `QTransform` of the item that is turned (`view: angled` on a
group, and `type: slab-wall`). Lengths are in the item's own coordinates; the camera works in 900ths of its height."""
from __future__ import annotations

from functools import lru_cache
from typing import Optional

import numpy as np
from PySide6.QtGui import QTransform

from LevityDash.lib.ui.slabs.camera import Camera, DESIGN_HEIGHT

__all__ = ['camera', 'turnTransform', 'depthTransform']


@lru_cache(maxsize=32)        # asked at every bounding rectangle: the numbers only change with a size or the turn
def camera(width: float, height: float, turn: float, margin: float = 18.0) -> Optional[Camera]:
	"""A camera `turn` degrees to one side and half that below, framing a `width` by `height` item so all of it stays inside."""
	if width <= 0 or height <= 0:
		return None
	unit = height / DESIGN_HEIGHT
	return Camera.frame(width / unit, DESIGN_HEIGHT, margin=margin, yaw=turn, pitch=turn / 2)


def _scaled(cam: Camera, unit: float, depth: float = 0.0) -> np.ndarray:
	return np.diag([unit, unit, 1.0]) @ cam.matrix(depth / unit) @ np.diag([1 / unit, 1 / unit, 1.0])


def _qt(m: np.ndarray) -> QTransform:
	return QTransform(*(float(v) for v in (m / m[2, 2]).T.ravel()))


def turnTransform(cam: Camera, height: float) -> QTransform:
	"""What the camera does to the item's own plane."""
	return _qt(_scaled(cam, height / DESIGN_HEIGHT))


@lru_cache(maxsize=256)
def depthTransform(cam: Camera, height: float, depth: float) -> QTransform:
	"""In the item's own coordinates, where the point `depth` behind (x, y) is seen: apply it, then `turnTransform`."""
	unit = height / DESIGN_HEIGHT
	return _qt(np.linalg.inv(_scaled(cam, unit)) @ _scaled(cam, unit, depth))
