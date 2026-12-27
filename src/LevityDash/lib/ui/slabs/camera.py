"""The angled view: a real camera to one side of the wall and a little below it. All in design units, y down, z into the wall."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

__all__ = ['Camera', 'DESIGN_HEIGHT']

#: A turned view is framed with the thing turned 900 units tall.
DESIGN_HEIGHT = 900.0


@dataclass(frozen=True)
class Camera:
	position: tuple[float, float, float]
	forward: tuple[float, float, float]
	right: tuple[float, float, float]
	down: tuple[float, float, float]
	focal: float
	centre: tuple[float, float]

	@classmethod
	def frame(cls, width: float, height: float, margin: float = 18.0, inset: float = 20.0, yaw: float = 10.0, pitch: float = 5.0, distance: float = 9000.0) -> 'Camera':
		"""Stand `yaw` degrees to the left and `pitch` below, then zoom until the wall (less `inset`) fills the picture less `margin`."""
		a, b = math.radians(yaw), math.radians(pitch)
		forward = np.array([math.sin(a) * math.cos(b), -math.sin(b), math.cos(a) * math.cos(b)])
		right = np.array([math.cos(a), 0.0, -math.sin(a)])
		down = np.cross(forward, right)
		position = np.array([width / 2, height / 2, 0.0]) - forward * distance

		def project(x, y):
			v = np.array([x, y, 0.0]) - position
			z = v @ forward
			return (v @ right) / z, (v @ down) / z

		# Roll half way back to level, so neither the rows nor the columns lean much.
		(ax, ay), (bx, by) = project(width / 2 - 40, height / 2), project(width / 2 + 40, height / 2)
		roll = 0.5 * math.atan2(by - ay, bx - ax)
		right, down = right * math.cos(roll) + down * math.sin(roll), down * math.cos(roll) - right * math.sin(roll)

		corners = [project(x, y) for x in (inset, width - inset) for y in (inset, height - inset)]
		xs, ys = [c[0] for c in corners], [c[1] for c in corners]
		focal = min((width - 2 * margin) / (max(xs) - min(xs)), (height - 2 * margin) / (max(ys) - min(ys)))
		centre = (width / 2 - focal * (min(xs) + max(xs)) / 2, height / 2 - focal * (min(ys) + max(ys)) / 2)
		return cls(*(tuple(map(float, v)) for v in (position, forward, right, down)), float(focal), centre)

	def matrix(self, depth: float = 0.0) -> np.ndarray:
		"""3 x 3: a point on the slabs' faces (x, y, 1) to the picture (x, y, w), in design units. `depth` moves the plane
		that far behind the faces (into the wall)."""
		p, f = np.array(self.position), np.array(self.forward)
		rows = [np.array(self.right), np.array(self.down), f]
		m = np.array([[r[0], r[1], r[2] * depth - (r @ p)] for r in rows])
		k = np.array([[self.focal, 0, self.centre[0]], [0, self.focal, self.centre[1]], [0, 0, 1]])
		return k @ m
