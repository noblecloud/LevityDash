"""Density: how much room a dashboard gives its type and spacing, for how far away it is read.

A theme's ``densities:`` section names sets of size tokens that replace the theme's ``sizes:`` while that density is
in force::

	densities:
	  room: {type_value: 160%, type_head: 200%, space_3: 6mm}     # read across a room: bigger, looser
	  near: {type_value: 110%, type_head: 140%, space_3: 3mm}     # read up close: denser

Nothing changes until a density is chosen, so a dashboard without one looks as it always has. The choice, strongest first:

1. ``select(name)`` at run time (the Dashboard > Density menu, or anything else that wants to: a presence sensor, a schedule).
2. ``density:`` at the root of the dashboard file.
3. ``[Display] density`` in ``config.toml``.

Changing it reloads the dashboard, because sizes are read once when items are built, exactly like a theme change.
This module only holds the choice and tells listeners: it is Qt-free so that whatever decides the density later (see
``presence`` below) needs nothing from the interface.

Switching automatically when someone is near the display
--------------------------------------------------------
Call ``select('near')`` when a person is close and ``select(None)`` (or ``select('room')``) when they leave. ``follow`` does the
bookkeeping: ``density.follow(lambda: sensor.near, near='near', far='room', hold=20)`` is all a plugin has to write. Nothing
calls it yet.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Optional

from LevityDash.lib.ui.colors import theme

_override: Optional[str] = None
_listeners: list[Callable[[Optional[str]], None]] = []


def available(spec: Any = None) -> list[str]:
	"""Names of the densities the theme (the active one, or the one ``spec`` names) defines."""
	try:
		return sorted((theme.decode(spec) if spec is not None else theme.active()).section('densities'))
	except theme.ThemeError:
		return []


def override() -> Optional[str]:
	"""The density somebody set at run time, if any."""
	return _override


def select(name: Optional[str]) -> bool:
	"""Choose a density now. ``None`` goes back to the dashboard's or the config's. Returns whether anything changed."""
	global _override
	name = str(name).strip().lower() if name else None
	if name == _override:
		return False
	_override = name
	for listener in list(_listeners):
		try:
			listener(name)
		except Exception:
			theme.log.exception('density listener failed')
	return True


def on_change(callback: Callable[[Optional[str]], None]):
	"""Run ``callback(name)`` after ``select`` changes the density. Held strongly: unregister with ``off_change``."""
	_listeners.append(callback)


def off_change(callback: Callable[[Optional[str]], None]):
	if callback in _listeners:
		_listeners.remove(callback)


def choose(dashboard: Any = None, config: Any = None) -> Optional[str]:
	"""The density in force: run-time choice, then the dashboard's, then the config's."""
	for value in (_override, dashboard, config):
		if value:
			return str(value).strip().lower()
	return None


def sizes(spec: Any, name: Optional[str]) -> dict[str, Any]:
	"""The theme's size tokens with the density's replacements laid over them. An unknown density is ignored with a warning."""
	chosen = theme.decode(spec)
	base = chosen.sizes()
	if not name:
		return base
	overrides = chosen.section('densities').get(name)
	if overrides is None:
		theme.log.warning(f'density {name!r} is not in theme {chosen.name!r} (it has: {", ".join(available(chosen)) or "none"}); using its sizes as they are')
		return base
	if not isinstance(overrides, dict):
		theme.log.warning(f'theme {chosen.name!r}: density {name!r} must be a mapping of size tokens')
		return base
	known = set(chosen.names('sizes'))
	if (stray := sorted(set(map(str, overrides)) - known)):
		theme.log.warning(f'theme {chosen.name!r}: density {name!r} sets {", ".join(stray)}, which are not size tokens ({", ".join(sorted(known))})')
	return {**base, **{k: chosen.resolve(v) for k, v in overrides.items() if k in known}}


class Follower:
	"""Holds a density while a condition is true, and lets go ``hold`` seconds after it stops. See ``follow``."""

	def __init__(self, active: Callable[[], bool], near: str, far: Optional[str], hold: float):
		self.active, self.near, self.far, self.hold = active, near, far, hold
		self._until = 0.0

	def poll(self, now: Optional[float] = None) -> Optional[str]:
		"""Call this on a timer, or when the sensor changes. Sets the density and returns it."""
		now = time.monotonic() if now is None else now
		if self.active():
			self._until = now + self.hold
		chosen = self.near if now < self._until else self.far
		select(chosen)
		return chosen


def follow(active: Callable[[], bool], near: str = 'near', far: Optional[str] = 'room', hold: float = 20.0) -> Follower:
	"""A ``Follower``: ``near`` while ``active()`` is true and for ``hold`` seconds after, ``far`` otherwise. Call ``poll()`` on a timer."""
	return Follower(active, near, far, float(hold))


def reset():
	"""Forget the run-time choice and every listener. For tests."""
	global _override
	_override = None
	_listeners.clear()
