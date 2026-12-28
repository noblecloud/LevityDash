from types import SimpleNamespace

from LevityDash.lib.ui.frontends.PySide.canvas import quickboard

QB = quickboard.QuickBoard


def _fake(clock):
	f = SimpleNamespace(paused=False, totals={}, _lastKey=1, _lastSyncAt=clock[0], _allDirty=False, _dirtyTiles=set(), _dirtyRects=[], _slide=None, _effects={},
	                    _layers={}, spins=False, _tickKey=None, syncs=0, signature=('cards',))
	f.__dict__['_pending'] = False
	f._cardSignature = lambda: f.signature
	f._quiet = lambda: QB._quiet(f)
	f.sync = lambda: (setattr(f, 'syncs', f.syncs + 1), setattr(f, '_lastSyncAt', clock[0]))
	return f


def test_a_quiet_board_skips_the_timer_sync_but_not_for_long(monkeypatch):
	clock = [100.0]
	monkeypatch.setattr(quickboard.time, 'monotonic', lambda: clock[0])
	f = _fake(clock)
	clock[0] += 0.1
	QB._tick(f)                 # first look: remembers the signature, syncs
	assert f.syncs == 1
	clock[0] += 0.1
	QB._tick(f)
	clock[0] += 0.1
	QB._tick(f)
	assert f.syncs == 1 and f.totals['ticks_skipped'] == 2
	clock[0] += 0.1
	QB._tick(f)                 # 0.3 s since the last sync: the safety net runs
	assert f.syncs == 2


def test_anything_pending_or_moved_syncs_at_once(monkeypatch):
	clock = [10.0]
	monkeypatch.setattr(quickboard.time, 'monotonic', lambda: clock[0])
	f = _fake(clock)
	f._tickKey = (f.signature, ())
	for change in (lambda: setattr(f, '_allDirty', True), lambda: f._dirtyTiles.add((0, 0)), lambda: f._dirtyRects.append(1),
	               lambda: setattr(f, '_slide', {}), lambda: f.__dict__.__setitem__('_pending', True),
	               lambda: f._layers.update({1: {'dirty': True, 'item': SimpleNamespace()}}), lambda: setattr(f, 'signature', ('moved',))):
		f._allDirty, f._dirtyTiles, f._dirtyRects, f._slide, f._layers = False, set(), [], None, {}
		f.__dict__['_pending'] = False
		f.signature = ('cards',)
		f._tickKey = (f.signature, ())
		clock[0] += 0.05
		f._lastSyncAt = clock[0] - 0.05
		assert QB._quiet(f) is True
		change()
		assert QB._quiet(f) is False


def test_a_paused_board_still_goes_through_sync(monkeypatch):
	clock = [1.0]
	monkeypatch.setattr(quickboard.time, 'monotonic', lambda: clock[0])
	f = _fake(clock)
	f.paused = True
	QB._tick(f)
	assert f.syncs == 1         # (`sync` itself returns at once while paused)
