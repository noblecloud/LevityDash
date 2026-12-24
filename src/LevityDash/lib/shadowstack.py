"""Stacked drop shadows: every shadow on the board is three layers, a tight one, a middle one and a far one, not one blur.

One blurred shadow leaves a dark smudge right at the edge and still has to be wide to read at a distance. Three layers
each light and each twice as soft as it is far (the web's ``0 1px 2px / 0 4px 8px / 0 16px 32px`` at about 6% black
apiece) keep the contact edge crisp and fade out gradually. The ratios are the post's: offsets 1 : 4 : 16, blur 2 : 8 : 32,
equal weight. Everything here is a share of the thing's size (its height or short side), so it looks the same on any display.

The sun still owns direction and length (`lib/light.py`): all layers fall the same way, the far one reaches the whole
`reach` and the near ones a 16th and a quarter of it; a low sun softens them all (`soften`) and an overcast sky nearly
removes them (`shadowStrength`).
"""

from dataclasses import dataclass

from LevityDash.lib import light as lightlib

__all__ = ['Layer', 'LAYERS', 'LAYER_COUNT', 'layers', 'dark']

#: Shares of the far layer: how much of the full offset and of the full blur each layer has (1/16, 1/4, 1).
SCALES = (1 / 16, 1 / 4, 1.0)
LAYER_COUNT = len(SCALES)
#: How much of the shadow's darkness each layer carries (equal, the post's three 6% layers).
WEIGHTS = (1 / 3, 1 / 3, 1 / 3)


@dataclass(frozen=True)
class Layer:
	"""One layer of a stack: `scale` of the full offset and blur (see ``SCALES``), `weight` of the darkness."""
	scale: float
	weight: float


LAYERS = tuple(Layer(s, w) for s, w in zip(SCALES, WEIGHTS))


def layers(light: lightlib.Light, size: float, depth: float, softness: float, direction: tuple[float, float]) -> list[tuple[float, float, float, float]]:
	"""The stack for ``light`` as ``(dx, dy, blur, weight)`` per layer, near to far, in the units of ``size``.

	``depth`` and ``softness`` are shares of ``size``: the far layer lies ``depth`` away (times the sun's `reach`) and is
	blurred by ``softness`` (times `soften`); ``direction`` is the unit vector the shadow falls along. The weights sum
	to 1; multiply by the shadow's own strength and `shadowStrength`.
	"""
	far = depth * size * lightlib.reach(light)
	blur = softness * size * lightlib.soften(light)
	dx, dy = direction
	return [(dx * far * l.scale, dy * far * l.scale, blur * l.scale, l.weight) for l in LAYERS]


def dark(light: lightlib.Light) -> float:
	"""How dark the whole stack is for this light, 0 to 1 (a share of the shadow's own strength)."""
	return lightlib.shadowStrength(light)
