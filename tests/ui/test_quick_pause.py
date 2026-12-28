import logging
from types import SimpleNamespace

from LevityDash.lib.ui.frontends.PySide.canvas import quickboard

QB = quickboard.QuickBoard


class _Win:
	def __init__(self):
		self.exposed, self.visible = True, True

	def isExposed(self):
		return self.exposed

	def isVisible(self):
		return self.visible


def _fake():
	item = SimpleNamespace(_quickPaused=False)
	f = SimpleNamespace(quick=_Win(), paused=False, _hiddenSince=None, _everExposed=False, fellBack=False, totals={}, _layers={1: {'item': item, 'dirty': False}},
	                    _effects={}, _allDirty=False, _sigLast='x', syncs=0)
	f.pause = lambda: QB.pause(f)
	f.resume = lambda: QB.resume(f)
	f.sync = lambda: setattr(f, 'syncs', f.syncs + 1)
	f.update = lambda: None
	return f, item


def test_it_never_pauses_before_the_window_was_exposed_or_while_it_is_not_visible(monkeypatch):
	monkeypatch.setattr(quickboard, '_PAUSE_AFTER', 0.0)
	f, item = _fake()
	f.quick.exposed = False
	QB._watchExposure(f)
	QB._watchExposure(f)
	assert not f.paused                       # never exposed yet: still starting
	f.quick.exposed = True
	QB._watchExposure(f)
	f.quick.exposed, f.quick.visible = False, False
	QB._watchExposure(f)
	QB._watchExposure(f)
	assert not f.paused                       # not even shown: nothing to say about it


def test_it_pauses_after_the_delay_and_resumes_with_one_full_sync(monkeypatch):
	monkeypatch.setattr(quickboard, '_PAUSE_AFTER', 5.0)
	clock = [100.0]
	monkeypatch.setattr(quickboard.time, 'monotonic', lambda: clock[0])
	f, item = _fake()
	QB._watchExposure(f)                      # exposed
	f.quick.exposed = False
	QB._watchExposure(f)
	clock[0] += 4.9
	QB._watchExposure(f)
	assert not f.paused                       # a Space swipe that comes back in time costs nothing
	clock[0] += 0.2
	QB._watchExposure(f)
	assert f.paused and item._quickPaused is True and f.totals['pauses'] == 1
	assert QB.sync.__get__(f)() is None and f.totals['paused_syncs'] == 1   # a sync while paused does nothing
	QB.sceneChanged(f, [])
	assert f._allDirty is True
	f.quick.exposed = True
	QB._watchExposure(f)
	assert not f.paused and item._quickPaused is False
	assert f.syncs == 1 and f._allDirty and f._sigLast is None and f._layers[1]['dirty'] is True   # one full sync, everything marked


def test_a_short_flicker_resets_the_timer(monkeypatch):
	monkeypatch.setattr(quickboard, '_PAUSE_AFTER', 5.0)
	clock = [0.0]
	monkeypatch.setattr(quickboard.time, 'monotonic', lambda: clock[0])
	f, _ = _fake()
	QB._watchExposure(f)
	f.quick.exposed = False
	QB._watchExposure(f)
	clock[0] += 4
	f.quick.exposed = True
	QB._watchExposure(f)
	f.quick.exposed = False
	clock[0] += 4
	QB._watchExposure(f)
	assert not f.paused
