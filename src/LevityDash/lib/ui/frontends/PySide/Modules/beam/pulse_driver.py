"""Shared frame-rate-capped loop driving every animated beam.

Mirrors the React project's `pulseDriver.ts`: one shared timer (~30 fps) instead of one
animation per beam. The driver keeps a clock in seconds. A beam reads the clock when it paints,
and evaluates its oscillators (`styles.pulse_values`) at that time.

Differences from `border-beam-qt`, which counted references:

- A beam *subscribes* while it has something to animate and *unsubscribes* when it is done.
  The timer runs only while at least one beam is subscribed, so a dashboard with no active
  beam pays nothing: no timer, no repaint.
- `set_time()` freezes the clock. A frozen driver ignores subscriptions until `unfreeze()`.
  Tests and renders freeze it so a frame is the same every run.
- The clock advances by the real time since the last tick (capped), not by a fixed 1/30 s.
  A slow machine then drops frames instead of slowing the animation.
- Beams report how long each paint took. When the paints take more than `_TARGET_DUTY` of a
  frame the interval grows (down to 4 fps), so a slow CPU is not kept busy painting the beams.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer

_MAX_STEP = 0.1  # seconds; a stalled GUI thread must not make the clock jump
_MIN_INTERVAL = 33  # ms; ~30 fps
_MAX_INTERVAL = 250  # ms; the slowest the driver will drop to
_TARGET_DUTY = 0.4  # share of each frame the beams may spend painting


class PulseDriver(QObject):
	"""Singleton. Frame-rate-capped shared clock for the beams."""

	_shared: PulseDriver | None = None

	def __init__(self) -> None:
		super().__init__()
		self._timer = QTimer(self)
		self._timer.setInterval(33)  # ~30fps, matching upstream
		self._timer.timeout.connect(self._tick)
		self._t = 0.0
		self._last = 0.0
		self._frozen = False
		self._subscribers: list = []
		self._paintCost = 0.0  # seconds spent painting since the last tick
		self._smoothCost = 0.0
		self._holders: list = []  # weak refs to items covering the dashboard (the radar popover): no beam is worth a frame

	@classmethod
	def shared(cls) -> PulseDriver:
		if cls._shared is None:
			cls._shared = PulseDriver()
		return cls._shared

	@property
	def t(self) -> float:
		"""Shared clock in seconds. It stands still while no beam is subscribed."""
		return self._t

	@property
	def frozen(self) -> bool:
		return self._frozen

	@property
	def running(self) -> bool:
		try:
			return self._timer.isActive()
		except RuntimeError:
			return False

	@property
	def subscriberCount(self) -> int:
		return len(self._subscribers)

	def set_time(self, value: float) -> None:
		"""Force the clock (tests, renders). Freezes the driver: the timer stops and stays stopped."""
		self._t = max(0.0, float(value))
		self._frozen = True
		# `stop()` must tolerate a dead QTimer: the interpreter destroys it first at shutdown.
		try:
			self._timer.stop()
		except RuntimeError:
			pass

	def unfreeze(self) -> None:
		self._frozen = False
		if self._subscribers:
			self._start()

	def subscribe(self, beam) -> None:
		"""Call `beam.tick(t)` on every frame until `unsubscribe`."""
		if beam not in self._subscribers:
			self._subscribers.append(beam)
		if not self._frozen:
			self._start()

	def unsubscribe(self, beam) -> None:
		try:
			self._subscribers.remove(beam)
		except ValueError:
			return
		if not self._subscribers:
			try:
				self._timer.stop()
			except RuntimeError:
				pass

	def _start(self) -> None:
		if self._holders and self.held:
			return
		try:
			if not self._timer.isActive():
				self._last = time.monotonic()
				self._timer.start()
		except RuntimeError:
			pass

	def hold(self, item) -> None:
		"""Pause every beam (the clock stops) while ``item``, a popover over the dashboard, is on a scene, or until `release`."""
		import weakref
		self._holders.append(weakref.ref(item))
		try:
			self._timer.stop()
		except RuntimeError:
			pass

	def release(self, item) -> None:
		self._holders = [ref for ref in self._holders if ref() is not None and ref() is not item]
		if not self.held and self._subscribers and not self._frozen:
			self._start()

	@property
	def held(self) -> bool:
		"""Whether a holder is still alive and on a scene (a popover dropped without `release` does not hold forever)."""
		import shiboken6
		alive = []
		for ref in self._holders:
			item = ref()
			try:
				if item is not None and shiboken6.isValid(item) and item.scene() is not None:
					alive.append(ref)
			except RuntimeError:
				pass
		self._holders = alive
		return bool(alive)

	def note_paint(self, seconds: float) -> None:
		"""A beam reports what one paint cost."""
		self._paintCost += seconds

	def _adapt(self) -> None:
		"""Stretch the frame interval while painting takes too large a share of it."""
		self._smoothCost = self._smoothCost * 0.7 + self._paintCost * 0.3
		self._paintCost = 0.0
		wanted = int(min(_MAX_INTERVAL, max(_MIN_INTERVAL, self._smoothCost * 1000.0 / _TARGET_DUTY)))
		if abs(wanted - self._timer.interval()) > 8:
			self._timer.setInterval(wanted)

	def _tick(self) -> None:
		if self._holders and self.held:
			self._timer.stop()
			return
		self._adapt()
		now = time.monotonic()
		self._t += min(now - self._last, _MAX_STEP)
		self._last = now
		for beam in tuple(self._subscribers):
			try:
				beam.tick(self._t)
			except RuntimeError:
				# The C++ item is gone (a dashboard reload) and nobody unsubscribed it.
				self.unsubscribe(beam)
