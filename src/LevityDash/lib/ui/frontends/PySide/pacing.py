"""How often the display actually gets a frame, and what asks for it.

    LEVITY_PACING=120 LevityDash          # seconds; one line a second on stdout

Per second it prints how many paints arrived, how many change-animation frames and goo wobble ticks were
asked for, and how long those frames took. A choppy animation on a display whose paints are cheap is a
pacing question, not a paint-cost one: either the driver ticks slower than the eye needs, or the frame it
asks for costs more than the gap it has.

Diagnostic only, off unless the variable is set; every hook is wrapped and unwrapped at the end.
"""
from __future__ import annotations

import os
import time
from typing import Optional

__all__ = ('install',)


def _say(line: str) -> None:
	try:
		print(line, flush=True)
	except Exception:  # noqa: BLE001
		pass


class _Pacing:
	def __init__(self, view, seconds: float):
		self.view = view
		self.seconds = seconds
		self.started = time.monotonic()
		self.paints: list = []
		self.frames: list = []
		self.frameTimes: list = []
		self.wobbles: int = 0
		self.band: list = []
		self.bandTimes: list = []
		self.steps: list = []
		self.trace: bool = os.environ.get('LEVITY_PACING_STEPS', '').strip() not in ('', '0')
		self.events: list = []
		self.stepStart = 0.0
		self._timer = None
		self._restore: list = []
		self._lastPaints: list = []

	def wrap(self) -> None:
		from LevityDash.lib.ui.frontends.PySide import texteffect, valuechange

		pacing = self

		log = getattr(self.view, 'frameLog', None)
		if log is not None:
			base = log.paint

			def paint(started, duration, share, _base=base):   # bound now: `base` is reassigned below
				try:
					pacing.paints.append(time.perf_counter())
					if pacing.trace:
						pacing.events.append(('paint', started, f'{duration * 1000:.0f}ms {share * 100:.0f}%'))
				except Exception:  # noqa: BLE001
					pass
				return _base(started, duration, share)

			log.paint = paint
			self._restore.append(lambda _base=base: setattr(log, 'paint', _base))   # bound now: `base` is reassigned below
		else:
			# No `LEVITY_FRAME_LOG`: the view paints only through `frameLog`, so a stub counts the paints.
			class paintCounter:
				def paint(self, started, duration, share):
					try:
						pacing.paints.append(time.perf_counter())
						if pacing.trace:
							pacing.events.append(('paint', started, f'{duration * 1000:.0f}ms {share * 100:.0f}%'))
					except Exception:  # noqa: BLE001
						pass
			self.view.frameLog = paintCounter()
			self._restore.append(lambda: setattr(self.view, 'frameLog', None))

		frame = valuechange.ChangeAnimator._frame

		def frameWrapped(animator, t):
			started = time.perf_counter()
			try:
				return frame(animator, t)
			finally:
				try:
					pacing.frames.append(started)
					pacing.frameTimes.append(time.perf_counter() - started)
				except Exception:  # noqa: BLE001
					pass

		valuechange.ChangeAnimator._frame = frameWrapped
		self._restore.append(lambda: setattr(valuechange.ChangeAnimator, '_frame', frame))

		tick = texteffect._tickWobblers

		def wobbleWrapped():
			try:
				pacing.wobbles += 1
			except Exception:  # noqa: BLE001
				pass
			return tick()

		texteffect._tickWobblers = wobbleWrapped
		self._restore.append(lambda: setattr(texteffect, '_tickWobblers', tick))

		try:
			from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Band import Band
		except Exception:  # noqa: BLE001
			Band = None
		if Band is not None:
			place = Band.place

			def placeWrapped(band, position=None):
				started = time.perf_counter()
				try:
					return place(band) if position is None else place(band, position)
				finally:
					try:
						pacing.band.append(time.perf_counter())
						pacing.bandTimes.append(time.perf_counter() - started)
						if pacing.trace:
							pacing.events.append(('place', started, f'{(time.perf_counter() - started) * 1000:.1f}'))
					except Exception:  # noqa: BLE001
						pass

			Band.place = placeWrapped
			self._restore.append(lambda: setattr(Band, 'place', place))

			advance, arrive = Band._advance, Band._arrive

			def advanceWrapped(band):
				try:
					pacing.stepStart = time.perf_counter()
					if pacing.trace:
						pacing.events = [('advance', pacing.stepStart, '')]
				except Exception:  # noqa: BLE001
					pass
				return advance(band)

			def arriveWrapped(band, position):
				try:
					happened = time.perf_counter()
					pacing.events.append(('arrive', happened, ''))
				except Exception:  # noqa: BLE001
					happened = None
				try:
					return arrive(band, position)
				finally:
					try:
						pacing.traceStep(happened)
					except Exception:  # noqa: BLE001
						pass

			Band._advance = advanceWrapped
			Band._arrive = arriveWrapped
			self._restore.append(lambda: setattr(Band, '_advance', advance))
			self._restore.append(lambda: setattr(Band, '_arrive', arrive))

			for name in ('_freeze', '_thaw'):
				base = getattr(Band, name)

				def timed(band, *args, _base=base, _name=name, **kwargs):
					started = time.perf_counter()
					try:
						return _base(band, *args, **kwargs)
					finally:
						try:
							pacing.steps.append((_name, time.perf_counter() - started))
							if pacing.trace:
								pacing.events.append((_name, started, f'{(time.perf_counter() - started) * 1000:.1f}'))
						except Exception:  # noqa: BLE001
							pass

				setattr(Band, name, timed)
				self._restore.append(lambda _name=name, _base=base: setattr(Band, _name, _base))

	def start(self) -> None:
		from PySide6.QtCore import QTimer
		self.wrap()
		if os.environ.get('LEVITY_PACING_STACKS', '').strip() not in ('', '0'):
			# A block long enough to lose frames is invisible in a per-second count: ask faulthandler what the
			# GUI thread was doing, from its own watchdog thread, every couple of seconds.
			try:
				import faulthandler
				faulthandler.dump_traceback_later(2.0, repeat=True)
				self._restore.append(lambda: faulthandler.cancel_dump_traceback_later())
			except Exception:  # noqa: BLE001
				pass
		self._timer = QTimer(self.view)
		self._timer.setInterval(1000)
		self._timer.timeout.connect(self.report)
		self._timer.start()
		_say(f'[pacing] {self.seconds:.0f} s, one line a second')

	def traceStep(self, ended=None) -> None:
		"""One band step, in order: what the GUI thread was doing and how long each gap ran between paints."""
		if not self.trace:
			return
		events, self.events = [e for e in self.events if e[1] >= self.stepStart], []
		if not events:
			return
		start = self.stepStart or events[0][1]
		finish = ended if ended is not None else events[-1][1]
		events.sort(key=lambda event: event[1])
		parts, last = [], start
		for index, (name, at, detail) in enumerate(events[:32]):
			parts.append(f'{name} +{(at - last) * 1000:.0f}' + (f'({detail})' if detail else ''))
			last = at
		biggest = max(((b[1] - a[1]) * 1000, b[0]) for a, b in zip(events, events[1:])) if len(events) > 1 else (0.0, '-')
		_say(f'[step] {(finish - start) * 1000:.0f} ms, worst interval {biggest[0]:.0f} before {biggest[1]} | ' + ' '.join(parts))

	def report(self) -> None:
		try:
			now = time.monotonic()
			paints, self.paints = self.paints, []
			frames, self.frames = self.frames, []
			times, self.frameTimes = self.frameTimes, []
			wobbles, self.wobbles = self.wobbles, 0
			band, self.band = self.band, []
			bandTimes, self.bandTimes = self.bandTimes, []
			steps, self.steps = self.steps, []
			gaps = [b - a for a, b in zip(paints, paints[1:])]
			slowest = f'{max(gaps) * 1000:6.1f}' if gaps else '     -'
			gap = f'{sorted(gaps)[len(gaps)//2] * 1000:5.1f}' if gaps else '    -'
			worst = f'{max(times) * 1000:6.1f}' if times else '     -'
			mean = f'{sum(times) / len(times) * 1000:6.1f}' if times else '     -'
			_say(f'[pacing] t={now - self.started:5.0f}s paints {len(paints):3d} gap {gap} worst {slowest} ms | '
			     f'anim frames {len(frames):3d} mean {mean} worst {worst} ms | band {len(band):3d} '
			     f'mean {(sum(bandTimes) / len(bandTimes) * 1000) if bandTimes else 0:5.1f} '
			     f'worst {(max(bandTimes) * 1000) if bandTimes else 0:6.1f} ms | wobble {wobbles:3d}'
			     + ''.join(f' | {name} {ms * 1000:.0f} ms' for name, ms in steps))
			if now - self.started >= self.seconds:
				self.finish()
		except Exception as error:  # noqa: BLE001
			_say(f'[pacing] report failed: {error!r}')

	def finish(self) -> None:
		try:
			if self._timer is not None:
				self._timer.stop()
				self._timer = None
			for restore in self._restore:
				try:
					restore()
				except Exception:  # noqa: BLE001
					pass
			self._restore = []
			_say('[pacing] done')
		except Exception:  # noqa: BLE001
			pass


def install(view) -> Optional[_Pacing]:
	"""Arm the pacing probe when `LEVITY_PACING` names a duration in seconds."""
	raw = os.environ.get('LEVITY_PACING', '').strip()
	if not raw:
		return None
	try:
		seconds = float(raw)
	except ValueError:
		seconds = 60.0
	try:
		pacing = _Pacing(view, seconds)
		pacing.start()
		return pacing
	except Exception as error:  # noqa: BLE001
		_say(f'[pacing] could not arm: {error!r}')
		return None
