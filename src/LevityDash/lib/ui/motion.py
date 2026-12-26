"""How a theme wants things to move.

A theme's ``motion:`` section sets two things for every dashboard that uses it::

	motion:
	  curve: spring        # smooth (default) or spring: the ease of a value change
	  change: roll         # change-animation for any text that does not set its own (default: none)
	  duration: 1.0        # scales every change animation's time (0.5 twice as quick; 0 turns them off)

A text that writes ``change-animation:`` itself, even ``none``, keeps its own. Qt is imported only where a curve is built.
"""
from __future__ import annotations

from math import cos, exp, pi, sin, sqrt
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

CROUCH = 0.16       # the part of a spring spent pulling back
PULL = 0.07         # how far back it pulls
SWINGS = 1.6        # full swings fitted into the rest of the time


def smooth(t: float) -> float:
	"""Ease in and out, 0 to 1."""
	t = min(1.0, max(0.0, t))
	return 4 * t ** 3 if t < 0.5 else 1 - (2 - 2 * t) ** 3 / 2


def spring(t: float, bounce: float = 0.5) -> float:
	"""0 to 1 the way a released spring goes: a small pull back, a fast run, past the end and back until it rests.

	`bounce` 0 stops dead; 0.5 runs about an eighth past the end; 1 a third past it, and swings a few times.
	"""
	if t <= 0:
		return 0.0
	if t >= 1:
		return 1.0
	bounce = min(1.0, max(0.0, bounce))
	pull = PULL * (0.4 + 1.2 * bounce) if bounce else 0.0
	if t < CROUCH:
		return -pull * sin(t / CROUCH * pi / 2) ** 2
	u = (t - CROUCH) / (1 - CROUCH)
	damping = 0.92 - 0.9 * bounce + 0.28 * bounce ** 2
	omega = 2 * pi * SWINGS / sqrt(1 - damping ** 2) if damping < 0.9 else 11.0
	damped = omega * sqrt(1 - damping ** 2)
	rest = exp(-damping * omega * u) * (cos(damped * u) + damping * omega / damped * sin(damped * u))
	return 1 - (1 + pull) * rest * (1 - u ** 4)        # the last factor lands it exactly at the end


def springSpeed(t: float, bounce: float = 0.5) -> float:
	"""How fast `spring` is going: 1 is the whole way in the whole time."""
	h = 0.004
	return (spring(t + h, bounce) - spring(t - h, bounce)) / (2 * h)


def drop(t: float, bounce: float = 0.5) -> float:
	"""0 to 1 under gravity, with a small hop where it lands. Never past 1."""
	t = min(1.0, max(0.0, t))
	land = 1 - 0.3 * min(1.0, max(0.0, bounce))
	if t < land:
		return (t / land) ** 2.2
	u = (t - land) / (1 - land) if land < 1 else 1.0
	return 1 - 0.1 * bounce * 4 * u * (1 - u)
