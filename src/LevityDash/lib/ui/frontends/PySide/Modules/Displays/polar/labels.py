"""How big the writing on a polar plot is, and where it sits.

Every size is a share of the plot's **radius** (middle to rim), never a pixel count, so one card
looks the same at 300 px in Studio and at 1400 px on the wall. There are two tiers, the same two
the radar uses: the compass letters and ring values are sized to be read across the room, the hour
stamps and the small line under the centre value to be read standing in front of it.

No Qt, so the arithmetic can be tested on its own.
"""
from dataclasses import dataclass
from typing import Optional

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.geometry import compassName, polarPoint

__all__ = [
	'BOLD_CARDINAL', 'BOLD_GAP', 'BOLD_PAD', 'boldCompassLabels', 'boldPlotRadius',
	'CARDINAL', 'COMPASS_GAP', 'DIRECTION', 'DETAIL', 'LabelSizes', 'POINT', 'RING', 'VALUE',
	'CompassLabel', 'compassLabels', 'compassRadius', 'labelSizes', 'ringLabelAngle', 'ringLabelRadius',
]

#: A share of the radius. The cardinals are the largest thing on the plot; the intercardinals and the
#: ring values one step down; the detail tier (hour stamps, the bearing under the centre value) below
#: that. A ring value at 0.1 R is about 20 px on a 400 px card — read from the far side of a room.
CARDINAL = 0.145
POINT = 0.105
RING = 0.100
DETAIL = 0.085
VALUE = 0.155
DIRECTION = 0.085

#: The compass letters hang on a circle this much outside the rim, as a share of the radius: clear of
#: the ring values, and far enough out that a letter's cap height never touches the rim.
COMPASS_GAP = 0.115


@dataclass(frozen=True)
class LabelSizes:
	"""The five sizes on a polar plot, all in the plot's pixels, all fixed multiples of its radius."""
	cardinal: float
	point: float
	ring: float
	detail: float
	value: float
	direction: float

	def compass(self, cardinal: bool) -> float:
		return self.cardinal if cardinal else self.point


def labelSizes(radius: float) -> LabelSizes:
	"""The sizes for a plot of ``radius``. Doubling the radius doubles every size and nothing else."""
	radius = max(0.0, float(radius))
	return LabelSizes(
		cardinal=radius * CARDINAL, point=radius * POINT, ring=radius * RING,
		detail=radius * DETAIL, value=radius * VALUE, direction=radius * DIRECTION,
	)


def compassRadius(radius: float) -> float:
	"""The circle the compass letters' centres sit on: just outside the rim."""
	return max(0.0, float(radius)) * (1.0 + COMPASS_GAP)


def ringLabelAngle(spokes: int) -> float:
	"""The screen angle of the ring values: halfway between two spokes, so a label never sits on one.

	A rose's petals and a trail's spokes are drawn by bearing, so they turn with the ``facing`` that
	the plot is drawn with; halfway between two of them is the same screen angle whatever the facing.
	"""
	if spokes < 1:
		raise ValueError(f'a plot has at least one spoke, not {spokes}')
	return 180.0 / spokes


def ringLabelRadius(radius: float, valueRadius: float, size: float) -> float:
	"""Where a ring value's centre goes: on its ring, except the outermost, which is pulled inside the
	rim so it cannot collide with a compass letter hung just beyond it."""
	return max(0.0, min(float(valueRadius), float(radius) - float(size) * 0.66))


@dataclass(frozen=True)
class CompassLabel:
	"""One compass letter: what it says, where its centre is, and how big it is drawn."""
	text: str
	degrees: float
	x: float
	y: float
	size: float
	cardinal: bool


def compassLabels(
	cx: float, cy: float, radius: float, points: int = 16, facing: float = 0.0,
	sizes: Optional[LabelSizes] = None,
) -> list[CompassLabel]:
	"""The compass letters round a plot whose ``facing`` bearing is at the top.

	The letters keep their own bearings — ``N`` still says ``N`` — only where each one sits turns with
	``facing``. All their centres share one circle (`compassRadius`), so the ring reads as a ring.
	"""
	if points not in (4, 8, 16):
		raise ValueError(f'a compass has 4, 8 or 16 points, not {points}')
	sizes = sizes if sizes is not None else labelSizes(radius)
	out = []
	for i in range(points):
		degrees = i * 360.0 / points
		name = compassName(degrees, points)
		cardinal = len(name) == 1
		x, y = polarPoint(cx, cy, compassRadius(radius), (degrees - facing) % 360.0)
		out.append(CompassLabel(name, degrees, x, y, sizes.compass(cardinal), cardinal))
	return out


#: The bold compass of the spokes, petals and dial roses. Only N, E, S and W, each a third of the radius
#: tall and hung this far outside the rim, so a card of 170 px still shows letters of 17 px that a room
#: can read. The plot shrinks to leave them room: letters reach 1 + BOLD_GAP + BOLD_CARDINAL/2 radii.
BOLD_CARDINAL = 0.32
BOLD_GAP = 0.25
BOLD_PAD = BOLD_GAP + BOLD_CARDINAL * 0.5 + 0.04


def boldPlotRadius(width: float, height: float) -> float:
	"""The rim's radius for a plot in a box this size, with room all round for the bold letters."""
	return max(1.0, min(float(width), float(height)) / 2 / (1.0 + BOLD_PAD))


def boldCompassLabels(cx: float, cy: float, radius: float, facing: float = 0.0) -> list[CompassLabel]:
	"""N, E, S and W on one circle just outside the rim, each a third of the radius tall."""
	size = max(0.0, float(radius)) * BOLD_CARDINAL
	out = []
	for i, name in enumerate('NESW'):
		degrees = i * 90.0
		x, y = polarPoint(cx, cy, max(0.0, float(radius)) * (1.0 + BOLD_GAP), (degrees - facing) % 360.0)
		out.append(CompassLabel(name, degrees, x, y, size, True))
	return out
