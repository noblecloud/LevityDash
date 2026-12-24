"""Stacked drop shadows: every shadow on the board is three soft layers, a tight one, a middle one and a far one.

One blurred shadow has to be dark to read at a distance, and then leaves a smudge right at the edge. Three light layers
(the web's ``0 1px 2px, 0 4px 8px, 0 16px 32px``) keep the contact edge crisp and fade out gradually. The ratios are
those: the layers lie at 1/16, 1/4 and all of the shadow's distance, and each is blurred in proportion to how far it is.
Everything is a share of the thing's size (a text's height, a card's short side), so it looks the same on any display.

`lib/light.py` still owns the direction, the length (`reach`), the softness (`soften`) and the darkness
(`shadowStrength`): all three layers fall the same way, and the far one stretches most. This module has only the numbers
and the array maths; `lib/ui/shadows.py` paints a stack for an outline.
"""

from typing import NamedTuple

__all__ = ['Layer', 'SCALES', 'WEIGHTS', 'REACH', 'SPREAD', 'EXTENT', 'stack', 'shift', 'blurStack']

#: Where each layer lies and how far it is blurred, as a share of the far one.
SCALES = (1 / 16, 1 / 4, 1.0)
#: How dark each layer is, as a share of the shadow's strength. They add up to more than 1 because a blur thins a
#: narrow stroke out: this is what keeps a digit's shadow as strong as the single one it replaced.
WEIGHTS = (0.5, 0.5, 0.75)
#: How much further than its `depth` the far layer falls, and how much wider than its `softness` it is blurred.
REACH, SPREAD = 1.5, 1.25
#: How far past the outline a layer can be seen, in blur radii (three box passes end exactly here).
EXTENT = 3.0


class Layer(NamedTuple):
	"""One layer, near to far: where it lies, its blur radius (a gaussian's sigma) and its darkness, 0 to 1."""
	dx: float
	dy: float
	blur: float
	weight: float


def stack(dx: float, dy: float, blur: float) -> tuple[Layer, ...]:
	"""The three layers of a shadow whose far layer lies ``(dx, dy)`` away and is blurred by ``blur``, near to far."""
	return tuple(Layer(dx * s, dy * s, blur * s, w) for s, w in zip(SCALES, WEIGHTS))


def shift(a, sx: int, sy: int):
	"""The 2-D array ``a`` moved by (sx, sy), with nothing where it came from."""
	import numpy as np
	out = np.zeros_like(a)
	h, w = a.shape[:2]
	xs0, xs1 = max(0, sx), min(w, w + sx)
	ys0, ys1 = max(0, sy), min(h, h + sy)
	if xs1 > xs0 and ys1 > ys0:
		out[ys0:ys1, xs0:xs1] = a[ys0 - sy:ys1 - sy, xs0 - sx:xs1 - sx]
	return out


def blurStack(mask, layers, blur):
	"""The stack thrown by ``mask`` (a float32 array, 0 to 1) as one array of the same size. ``layers`` are in its pixels
	and ``blur`` is the function that blurs ``(array, radius)``. Layers lie over each other as light does: what one lets
	through the next one dims."""
	import numpy as np
	through = np.ones_like(mask)
	for layer in layers:
		one = shift(mask, round(layer.dx), round(layer.dy))
		if layer.blur >= 0.5:
			one = blur(one, max(1.0, layer.blur))
		through *= 1.0 - np.clip(one, 0.0, 1.0) * layer.weight
	return 1.0 - through
