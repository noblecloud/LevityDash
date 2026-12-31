"""How a theme wants things to move.

A theme's ``motion:`` section sets two things for every dashboard that uses it::

	motion:
	  curve: spring        # smooth (default) or spring: the ease of a value change
	  change: roll         # change-animation for any text that does not set its own (default: none)
	  duration: 1.0        # scales every change animation's time (0.5 twice as quick; 0 turns them off)

A text that writes ``change-animation:`` itself, even ``none``, keeps its own. Qt is imported only where a curve is built.
"""
from __future__ import annotations

from math import cos, exp, log, pi, sin, sqrt
from typing import Any

from LevityDash.lib.ui.colors import theme

CURVES = ('smooth', 'spring')


def settings() -> dict[str, Any]:
	"""The active theme's ``motion:`` mapping, with the keys of the themes it extends."""
	try:
		return theme.active().section('motion')
	except Exception:
		return {}


def curveName() -> str:
	name = str(settings().get('curve') or 'smooth').strip().lower()
	return name if name in CURVES else 'smooth'


def curve():
	"""The easing curve for a value change: an ease out, or a spring that settles with a small overshoot."""
	from PySide6.QtCore import QEasingCurve
	if curveName() == 'spring':
		easing = QEasingCurve(QEasingCurve.Type.OutBack)
		easing.setOvershoot(1.2)
		return easing
	return QEasingCurve(QEasingCurve.Type.OutCubic)


def defaultChange():
	"""The theme's ``change:`` as a ``ChangeSpec`` for text that sets none of its own, or None."""
	value = settings().get('change')
	if not value or str(value).strip().lower() == 'none':
		return None
	from LevityDash.lib.ui.value_change import parse
	try:
		return parse(value)
	except Exception:
		return None


def durationScale() -> float:
	"""A factor on every change animation's time. 1 unless the theme's ``motion.duration`` says otherwise."""
	try:
		return max(0.0, float(settings().get('duration', 1.0)))
	except (TypeError, ValueError):
		return 1.0


# section curves without Qt: a share of the way for a share of the time

SETTLE = 9.0       # how quickly a spring comes to rest: what is left of the way shrinks by e this many times


def smooth(t: float) -> float:
	"""Ease in and out, 0 to 1."""
	t = min(1.0, max(0.0, t))
	return 4 * t ** 3 if t < 0.5 else 1 - (2 - 2 * t) ** 3 / 2


def spring(t: float, bounce: float = 0.5) -> float:
	"""0 to 1 the way a well damped spring goes: off at once, fast, and at rest without a wobble.

	`bounce` 0 stops dead; 0.5 runs about a hundredth past the end and settles; 1 about a twentieth. It never pulls back
	first and never swings a second time: on a card that reads as a cartoon.
	"""
	if t <= 0:
		return 0.0
	if t >= 1:
		return 1.0
	damping = 0.98 - 0.28 * min(1.0, max(0.0, bounce))
	omega = SETTLE / damping
	damped = omega * sqrt(1 - damping ** 2)
	rest = exp(-SETTLE * t) * (cos(damped * t) + SETTLE / damped * sin(damped * t))
	return 1 - rest * (1 - t ** 4)        # the last factor lands it exactly at the end


def drop(t: float, bounce: float = 0.5) -> float:
	"""0 to 1 under gravity, with the least of a hop where it lands. Never past 1."""
	t = min(1.0, max(0.0, t))
	land = 1 - 0.16 * min(1.0, max(0.0, bounce))
	if t < land:
		return (t / land) ** 2.2
	u = (t - land) / (1 - land) if land < 1 else 1.0
	return 1 - 0.03 * bounce * 4 * u * (1 - u)


# moving-coil ballistics: a meter movement with inertia and damping

BALLISTICS_DAMPING = 0.7          # ~4.6 % overshoot: a faint swing past the mark, then still
_BALLISTICS_TAIL = 0.005          # settle when the envelope is this share of the step
_BALLISTICS_CACHE: dict[float, tuple[float, float]] = {}


def _ballisticsScale(damping: float) -> tuple[float, float]:
	"""``(tau90, tauSettle)`` for a unit natural frequency at ``damping`` (ratio of critical).

	The step response is the well-known second-order underdamped one::

	    x(tau) = 1 - e^(-z*tau) * (cos(wd*tau) + z/wd * sin(wd*tau))

	``tau90`` is the first time it reaches 0.9, ``tauSettle`` the time after which the
	error envelope is under ``_BALLISTICS_TAIL`` for good, so the caller can normalise
	both to the requested rise/fall time. Cached per damping.
	"""
	damping = min(0.999, max(0.05, float(damping)))
	if (cached := _BALLISTICS_CACHE.get(damping)) is not None:
		return cached
	wd = sqrt(1.0 - damping ** 2)

	def response(tau: float) -> float:
		return 1.0 - exp(-damping * tau) * (cos(wd * tau) + damping / wd * sin(wd * tau))

	# The first crossing of 0.9 sits before the first peak (pi/wd): bisect there.
	lo, hi = 0.0, pi / wd
	for _ in range(60):
		mid = (lo + hi) / 2
		if response(mid) < 0.9:
			lo = mid
		else:
			hi = mid
	tau90 = (lo + hi) / 2
	# The envelope of the error is exp(-z*tau)/sqrt(1-z²); solving that for the tail
	# gives a settle time that holds regardless of where the oscillation is.
	tauSettle = -log(_BALLISTICS_TAIL * wd) / damping
	_BALLISTICS_CACHE[damping] = (tau90, tauSettle)
	return tau90, tauSettle


def ballisticsDuration(time_to_90: float, damping: float = BALLISTICS_DAMPING) -> float:
	"""Seconds for a movement to reach 90 % in ``time_to_90`` and come to rest.

	A needle swings, overshoots a little and settles; this is how long the swing runs
	(until the error is under half a percent of the step).
	"""
	time_to_90 = max(float(time_to_90), 0.0)
	if time_to_90 <= 0:
		return 0.0
	tau90, tauSettle = _ballisticsScale(damping)
	return time_to_90 * tauSettle / tau90


def ballisticsStep(
	t: float,
	time_to_90: float,
	direction: int = 1,
	damping: float = BALLISTICS_DAMPING,
) -> float:
	"""Progress 0 to 1 toward the target at ``t`` seconds after a step starts.

	``time_to_90`` is the rise time when the needle goes up, the fall time when it goes
	down; the caller picks which from ``direction`` (a negative direction uses the fall
	time). ``direction`` only names the intent here - the returned fraction is always
	for the move toward the target, so overshoot above 1 is past the target. The curve
	reaches 0.9 at ``t == time_to_90`` and returns exactly 1 once rested.
	"""
	if t <= 0:
		return 0.0
	time_to_90 = max(float(time_to_90), 0.0)
	if time_to_90 <= 0:
		return 1.0
	if t >= ballisticsDuration(time_to_90, damping):
		return 1.0
	tau90, _ = _ballisticsScale(damping)
	wd = sqrt(1.0 - damping ** 2)
	tau = (tau90 / time_to_90) * float(t)
	return 1.0 - exp(-damping * tau) * (cos(wd * tau) + damping / wd * sin(wd * tau))
