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
#: The post's far layer blurs twice as wide as it is far (32 over 16); the text effects' `softness` is a tighter default,
#: so the stack widens it, and it darkens the stack so several light layers still lift a number off a bright sky.
SOFTEN = 2.0
STRENGTH = 3.2
#: How much further the far layer falls than the effect's `depth` says (the single shadow it replaces sat at `depth`).
REACH = 1.5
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


def blurStack(alpha, offsets, radius: float, blur, downscale: int = 3, grow: bool = True):
	"""The stack's shadow of ``alpha`` (a float32 2-D array, 0 to 1) as one array, weights summed, for a picture too big
	to blur three times at full size (the graph plot).

	``offsets`` is the far layer's ``(dx, dy)`` in pixels, ``radius`` its blur radius in pixels and ``blur`` the function
	that blurs ``(array, radius)``. The mask is shrunk by ``downscale`` once, the three layers are shifted and blurred at
	that size (a ninth of the pixels at 3), summed, and grown back once with a linear filter: a shadow is soft by nature,
	so only the near layer's edge loses anything, and it keeps a pixel or two of softness. With ``grow`` false the
	result stays at the shrunk size (the caller scales it up, a picture-scaling call being faster than numpy's)."""
	import numpy as np
	h, w = alpha.shape
	f = max(1, int(downscale))
	if f > 1:
		hh, ww = -(-h // f), -(-w // f)
		pad = np.zeros((hh * f, ww * f), np.float32)
		pad[:h, :w] = alpha
		small = pad.reshape(hh, f, ww, f).mean(axis=(1, 3), dtype=np.float32)
	else:
		small = alpha
	total = np.zeros(small.shape, np.float32)
	for layer in LAYERS:
		x, y = round(offsets[0] * layer.scale / f), round(offsets[1] * layer.scale / f)
		shifted = np.roll(small, (y, x), axis=(0, 1))
		total += np.clip(blur(np.ascontiguousarray(shifted), max(1.0, radius * layer.scale / f)), 0, 1) * layer.weight
	if f > 1 and grow:
		from scipy import ndimage
		total = ndimage.zoom(total, f, order=1)[:h, :w]
	return total
