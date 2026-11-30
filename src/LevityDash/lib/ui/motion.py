"""How a theme wants things to move.

A theme's ``motion:`` section sets two things for every dashboard that uses it::

	motion:
	  curve: spring        # smooth (default) or spring: the ease of a value change
	  change: roll         # change-animation for any text that does not set its own (default: none)
	  duration: 1.0        # scales every change animation's time (0.5 twice as quick; 0 turns them off)

A text that writes ``change-animation:`` itself, even ``none``, keeps its own. Qt is imported only where a curve is built.
"""
from __future__ import annotations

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
