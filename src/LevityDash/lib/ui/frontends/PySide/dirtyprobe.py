"""Who repaints, and what does a repaint cost?

    LEVITY_DIRTY_PROBE=30 LEVITY_DIRTY_LOG=/tmp/dirty.json LevityDash

For `LEVITY_DIRTY_PROBE` seconds (after `LEVITY_DIRTY_PROBE_DELAY`, default 20 s, so the load is not
counted) records, per item class:

* `paint` - how many items were painted, total and worst time. An item with a cache mode is not
  painted on a repaint it did not cause (Qt draws its pixmap), so these are the items that actually
  re-rasterise;
* `update` - how many times an item announced a change. That is the repaint a frame is spent on even
  when nothing visible moved;
* `changed` - scene-level dirty rects, and the class of the visible items inside them;
* `callers` - who asked for a scene or viewport repaint, with the Python stack that did it (a full-scene
  dirty rect only says *that* the window repaints, not what caused it);
* `items` - the individual items that spent the most time in `paint`, with their size and cache mode.

Diagnostic only, off unless the variable is set. Every hook is wrapped: a probe that raises inside a
paint would blank the dashboard.
"""
from __future__ import annotations

import collections
import json
import os
import time
import traceback
from typing import Optional

__all__ = ('install',)


def _say(line: str) -> None:
	try:
		print(line, flush=True)
	except Exception:  # noqa: BLE001
		pass


def _name(item) -> str:
	try:
		parent = item.parentItem()
		tail = '<' + type(parent).__name__ + '>' if parent is not None else ''
		return (type(item).__name__ or 'QGraphicsItem') + tail
	except Exception:  # noqa: BLE001
		return '?'


class _PaintStats:
	"""Class-level wrappers over QGraphicsItem.paint/update, installed once."""

	def __init__(self):
		self.paints: collections.Counter = collections.Counter()
		self.paintTime: collections.Counter = collections.Counter()
		self.paintWorst: dict = {}
		self.updates: collections.Counter = collections.Counter()
		self.setPaths: collections.Counter = collections.Counter()
		self.updateCallers: collections.Counter = collections.Counter()
		self.textPaints: collections.Counter = collections.Counter()
		self.textTime: collections.Counter = collections.Counter()
		self.updateArea: collections.Counter = collections.Counter()
		self.itemStats: dict = {}          # id(item) -> [name, paints, seconds, (w, h), cache mode]
		self.callers: collections.Counter = collections.Counter()
		self.stacks: dict = {}             # caller signature -> one stack, the first time it was seen
		self.on = False

	def install(self):
		from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem
		if getattr(QGraphicsItem, '_perf17Wrapped', False):
			return
		paint = QGraphicsItem.paint
		update = QGraphicsItem.update
		setPath = QGraphicsPathItem.setPath
		stats = self

		def setPathWrapped(item, path):
			if stats.on:
				try:
					stats.setPaths[_name(item)] += 1
				except Exception:  # noqa: BLE001
					pass
			return setPath(item, path)

		def paintWrapped(item, painter, option, widget=None):
			if not stats.on:
				return paint(item, painter, option, widget)
			key = _name(item)
			started = time.perf_counter()
			try:
				return paint(item, painter, option, widget)
			finally:
				took = time.perf_counter() - started
				stats.paints[key] += 1
				stats.paintTime[key] += took
				if took > stats.paintWorst.get(key, 0.0):
					stats.paintWorst[key] = took
				try:
					entry = stats.itemStats.get(id(item))
					if entry is None:
						rect = item.boundingRect()
						try:
							cache = item.cacheMode().name
						except Exception:  # noqa: BLE001
							cache = '?'
						entry = stats.itemStats[id(item)] = [key, 0, 0.0, (round(rect.width(), 1), round(rect.height(), 1)), cache]
					entry[1] += 1
					entry[2] += took
				except Exception:  # noqa: BLE001
					pass

		def updateWrapped(item, *args):
			if stats.on:
				try:
					key = _name(item)
					stats.updates[key] += 1
					if stats.updates[key] % 25 == 0:
						frames = traceback.extract_stack(limit=8)[:-2]
						for frame in reversed(frames):
							if 'PySide6' not in frame.filename and 'dirtyprobe' not in frame.filename:
								stats.updateCallers[f'{key} <- {os.path.basename(frame.filename)}:{frame.name}'] += 1
								break
					if args and hasattr(args[0], 'width'):
						stats.updateArea[key] += args[0].width() * args[0].height()
				except Exception:  # noqa: BLE001
					pass
			return update(item, *args)

		QGraphicsPathItem.setPath = setPathWrapped
		QGraphicsItem.paint = paintWrapped
		QGraphicsItem.update = updateWrapped
		QGraphicsItem._perf17Wrapped = True

	def _note(self, kind: str, extra: str = '') -> None:
		"""One repaint request, attributed to the first Python frame in LevityDash that asked for it."""
		try:
			if not self.on:
				return
			frames = [f for f in traceback.extract_stack(limit=16)[:-2]
			          if 'PySide6' not in f.filename and 'dirtyprobe' not in f.filename]
			if not frames:
				return
			last = frames[-1]
			sig = f'{kind}{extra} <- {os.path.basename(last.filename)}:{last.name}'
			self.callers[sig] += 1
			if sig not in self.stacks:
				self.stacks[sig] = traceback.format_list(frames[-6:])
		except Exception:  # noqa: BLE001
			pass

	def installRepaintHooks(self) -> None:
		"""Scene invalidate/update and the view's own `viewport().update()`, each with its caller's stack."""
		from PySide6.QtWidgets import QGraphicsScene, QGraphicsView, QWidget
		if getattr(QGraphicsScene, '_perf17RepaintWrapped', False):
			return
		invalidate, sceneUpdate, widgetUpdate = QGraphicsScene.invalidate, QGraphicsScene.update, QWidget.update
		stats = self

		def invalidateWrapped(scene, rect, layers=None):
			stats._note('scene.invalidate', f' {rect.width():.0f}x{rect.height():.0f}')
			return invalidate(scene, rect) if layers is None else invalidate(scene, rect, layers)

		def sceneUpdateWrapped(scene, rect=None):
			stats._note('scene.update', '' if rect is None else f' {rect.width():.0f}x{rect.height():.0f}')
			return sceneUpdate(scene) if rect is None else sceneUpdate(scene, rect)

		def widgetUpdateWrapped(widget, *args):
			try:
				parent = widget.parent()
				if stats.on and isinstance(parent, QGraphicsView) and parent.viewport() is widget:
					stats._note('viewport.update')
			except Exception:  # noqa: BLE001
				pass
			return widgetUpdate(widget, *args)

		QGraphicsScene.invalidate = invalidateWrapped
		QGraphicsScene.update = sceneUpdateWrapped
		QWidget.update = widgetUpdateWrapped
		QGraphicsScene._perf17RepaintWrapped = True

	def report(self, elapsed: float) -> list:
		lines = ['[paint] item class: setPath()/s | update()/s']
		rows = sorted(self.paintTime.items(), key=lambda kv: -kv[1])[:18]
		lines += ['[update] ' + f'{n} {where}' for where, n in self.updateCallers.most_common(15)]
		lines += ['[text] ' + f'{n / elapsed:.1f}/s {self.textTime[k] / elapsed * 1000:.0f} ms/s {k}'
		          for k, n in self.textPaints.most_common(12)]
		worst = sorted(self.itemStats.values(), key=lambda e: -e[2])[:12]
		lines += ['[worst] ' + f'{e[2] / elapsed * 1000:7.1f} ms/s {e[1] / elapsed:6.1f}/s {e[3][0]:.0f}x{e[3][1]:.0f} {e[4]} {e[0]}'
		          for e in worst]
		lines += ['[repaint] ' + f'{n / elapsed:6.1f}/s {sig}' for sig, n in self.callers.most_common(14)]
		keys = set(self.updates) | set(self.setPaths)
		for key in sorted(keys, key=lambda k: -(self.setPaths[k] + self.updates[k]))[:20]:
			lines.append(f'{self.setPaths[key] / elapsed:8.1f}/s | {self.updates[key] / elapsed:7.1f}/s  {key}')
		return lines


class _Probe:
	def __init__(self, scene, path: str):
		self.scene = scene
		self.path = path
		self.stats = _PaintStats()
		self.events = 0
		self.classes: collections.Counter = collections.Counter()
		self.areas: list = []
		self._conn = None
		self._started = 0.0

	def start(self) -> None:
		try:
			self.stats.install()
			self.stats.installRepaintHooks()
			self.stats.on = True
			self._hide()
			self._countTextPaints()
			self._conn = self.scene.changed.connect(self._onChanged)
			self._started = time.monotonic()
			_say(f'[dirty] probing {len(self.scene.items())} items')
			modes = collections.Counter()
			for item in self.scene.items():
				if type(item).__name__ in ('Text', 'ValueLabelTextBox', 'ClockComponentTextBox', 'ClockComponent'):
					try:
						modes[f'{type(item).__name__}:{item.cacheMode().name}'] += 1
					except Exception:  # noqa: BLE001
						pass
			_say('[dirty] text cache modes: ' + ', '.join(f'{k}={v}' for k, v in modes.most_common()))
		except Exception as e:  # noqa: BLE001
			_say(f'[dirty] could not hook the scene: {e}')

	def _countTextPaints(self) -> None:
		"""Count Text paints by class: a Python subclass's `paint` is dispatched through its own class dict."""
		try:
			from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text as TextItem
		except Exception as e:  # noqa: BLE001
			_say(f'[dirty] text import failed: {e}')
			return
		stats = self.stats
		base = TextItem.paint

		def paint(self, painter, option, widget=None):
			key = _name(self)
			stats.textPaints[key] += 1
			started = time.perf_counter()
			try:
				return base(self, painter, option, widget)
			finally:
				stats.textTime[key] += time.perf_counter() - started

		if not getattr(TextItem, '_perf17TextWrapped', False):
			TextItem.paint = paint
			TextItem._perf17TextWrapped = True

	def _hide(self) -> None:
		"""`LEVITY_HIDE=Border,Text`: hide every visible item whose class contains one of these, to price it."""
		wanted = [part.strip().lower() for part in os.environ.get('LEVITY_HIDE', '').split(',') if part.strip()]
		if not wanted:
			return
		hidden = collections.Counter()
		try:
			for item in self.scene.items():
				name = type(item).__name__.lower()
				if any(part in name for part in wanted) and item.isVisible():
					item.setVisible(False)
					hidden[type(item).__name__] += 1
		except Exception as e:  # noqa: BLE001
			_say(f'[dirty] hide failed: {e}')
		_say('[dirty] hidden: ' + ', '.join(f'{k}={v}' for k, v in hidden.most_common()))


	def _onChanged(self, rects) -> None:
		try:
			self.events += 1
			for rect in list(rects)[:8]:
				if len(self.areas) < 20000:
					self.areas.append((round(time.monotonic() - self._started, 2), round(rect.x(), 1), round(rect.y(), 1),
					                   round(rect.width(), 1), round(rect.height(), 1)))
				seen = 0
				for item in self.scene.items(rect):
					if item.isVisible():
						self.classes[_name(item)] += 1
						seen += 1
						if seen >= 6:
							break
		except Exception as e:  # noqa: BLE001
			if self.events < 5:
				_say(f'[dirty] changed handler failed: {e}')

	def finish(self) -> None:
		try:
			self.stats.on = False
			if self._conn is not None:
				self.scene.changed.disconnect(self._onChanged)
				self._conn = None
			elapsed = max(time.monotonic() - self._started, 1e-6)
			lines = [f'[dirty] {self.events} changed events in {elapsed:.1f} s ({self.events / elapsed:.1f}/s)'] + \
			        self.stats.report(elapsed) + \
			        ['[dirty] item classes inside dirty rects: ' + ', '.join(
				        f'{name}={count}' for name, count in self.classes.most_common(14))]
			_say('\n'.join(lines))
			if self.path:
				stacks = {sig: ''.join(self.stats.stacks.get(sig, [])) for sig in list(self.stats.callers)[:24]}
				_say('[dirty] stacks:\n' + '\n'.join(f'{sig}\n{stack}' for sig, stack in stacks.items()))
				with open(self.path, 'w') as f:
					json.dump({'events': self.events, 'elapsed': elapsed, 'classes': self.classes.most_common(),
					           'callers': self.stats.callers.most_common(), 'stacks': stacks,
					           'items': sorted(self.stats.itemStats.values(), key=lambda e: -e[2])[:40],
					           'paints': self.stats.paints.most_common(), 'paint_s': self.stats.paintTime.most_common(),
					           'paint_worst': {k: round(v, 5) for k, v in self.stats.paintWorst.items()},
					           'updates': self.stats.updates.most_common(), 'rects': self.areas,
					           'update_callers': self.stats.updateCallers.most_common()}, f, default=str)
		except Exception as e:  # noqa: BLE001
			_say(f'[dirty] finishing failed: {e}')


def install(view, seconds: Optional[float] = None) -> Optional[_Probe]:
	"""Start a probe on `view`'s scene when `LEVITY_DIRTY_PROBE` is set; returns it or None."""
	raw = os.environ.get('LEVITY_DIRTY_PROBE', '').strip()
	if not raw:
		return None
	try:
		length = float(seconds if seconds is not None else raw)
	except ValueError:
		length = 30.0
	try:
		delay = float(os.environ.get('LEVITY_DIRTY_PROBE_DELAY', '20'))
	except ValueError:
		delay = 20.0
	scene = getattr(view, 'graphicsScene', None) or view.scene()
	if scene is None:
		return None
	probe = _Probe(scene, os.environ.get('LEVITY_DIRTY_LOG', '').strip())
	if probe.path:  # two windows in one run must not overwrite each other's report
		probe.path = f'{probe.path}.{os.getpid()}'

	from PySide6.QtCore import QTimer
	QTimer.singleShot(int(max(delay, 0.0) * 1000), probe.start)
	QTimer.singleShot(int((max(delay, 0.0) + max(length, 1.0)) * 1000), probe.finish)
	_say(f'[dirty] probe armed: {length:.0f} s after {delay:.0f} s')
	return probe
