"""How much frost a window would carry in this weather, for `glass: {ice: auto}`.

Qt-free. The frost itself is drawn by the Qt Quick glass (`devtools/glass_quick/shaders/ice.frag`); this only says how far it
has grown, 0 (none) to 1 (frozen over). It follows the air temperature outside, and dry air makes less of it.
"""
from __future__ import annotations

import math
from typing import Optional

__all__ = ('fromWeather',)

#: (degrees C, ice) in humid air; straight between the points, level beyond the ends.
_COLD = ((-15.0, 1.0), (-8.0, 0.68), (-3.0, 0.35), (0.0, 0.0))
_HUMID = 80.0       # % relative humidity from which there is all the water the ice needs, and what is assumed without a reading
_DRY = 20.0         # at or under this, only `_DRY_SHARE` of it forms
_DRY_SHARE = 0.4


def fromWeather(tempC: Optional[float], humidity: Optional[float] = None) -> float:
	"""0..1 from the temperature in Celsius and the relative humidity in percent. No temperature, or one above freezing, is no ice."""
	if tempC is None or not math.isfinite(tempC) or tempC >= _COLD[-1][0]:
		return 0.0
	amount = _COLD[0][1]
	for (t0, a0), (t1, a1) in zip(_COLD, _COLD[1:]):
		if t0 <= tempC < t1:
			amount = a0 + (a1 - a0) * (tempC - t0) / (t1 - t0)
			break
	if humidity is None or not math.isfinite(humidity):
		humidity = _HUMID
	wet = min(1.0, max(0.0, (humidity - _DRY) / (_HUMID - _DRY)))
	return float(amount * (_DRY_SHARE + (1.0 - _DRY_SHARE) * wet))
