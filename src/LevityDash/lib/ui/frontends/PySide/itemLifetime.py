"""Disposal of graphics items that Python, not Qt, owns.

A ``QGraphicsItem`` is not a ``QObject``: there is no ``deleteLater()`` for it,
and it dies the instant its last Python reference goes.  That is unsafe inside a
paint.  ``QGraphicsView::paintEvent`` first collects the items it will draw into
its own list of raw pointers, then asks each one for its bounds and paints it.
A ``boundingRect`` or ``paint`` override that drops the last reference to
another item - a realtime display rebuilding its labels, a graph swapping a
plot, a text item replacing its glyph parts - frees an item the pass still
holds, and the next call reads freed memory.  That is the crash in
``QGraphicsRectItemWrapper::boundingRect`` → ``Sbk_GetPyOverride``: shiboken
looks a Python override up on a wrapper that no longer exists.

The scene's own bookkeeping (the BSP index, the focus and drag lists) is just as
sensitive: it may only change between event-loop turns, never from inside a
callback Qt is making on an item.

So every teardown path hands its items to :func:`dispose`, which takes them out
of the scene *now* (nothing can paint them again) and holds the last reference
until the event loop turns, when no paint is on the stack.  Freeing then is an
ordinary refcount drop on the GUI thread, at a point Qt chose.
"""
from typing import List, Optional

from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib.utils import utilLog
from LevityDash.lib.utils.shared import callOnMainThread, isMainThread, singleShotSafe

__all__ = ['dispose', 'detachView']

#: Items out of the scene, waiting for the event loop to turn. Holding the
#: reference is the whole mechanism: empty the list and Python frees them.
_queue: List[QGraphicsItem] = []

#: Items handed over from a worker thread: held (never dereferenced) until the
#: GUI thread can remove them, because even ``scene()`` off the GUI thread is
#: unsafe on an item the GUI thread may be painting.
_fromWorker: List[QGraphicsItem] = []

_scheduled = False


def _detach(item: QGraphicsItem) -> None:
	"""Take ``item`` out of its scene and unparent it. GUI thread only."""
	try:
		scene = item.scene()
	except RuntimeError:  # the C++ item is already gone; nothing to detach
		return
	if scene is not None:
		scene.removeItem(item)
	try:
		if item.parentItem() is not None:
			item.setParentItem(None)
	except RuntimeError:
		pass


def _drain() -> None:
	"""Release a turn's worth of items. GUI thread, between paints."""
	global _scheduled
	_scheduled = False
	if not isMainThread():  # a queued slot can land on a worker if it was asked there
		_schedule()
		return
	batch, _queue[:] = list(_queue), []
	# An item re-claimed in between (put back in a scene, or re-parented - a
	# figure reparents the plot straight after removeItem) is kept alive by its
	# new owner, so dropping the whole batch frees only what is still unowned.
	del batch


def _schedule() -> None:
	global _scheduled
	if _scheduled:
		return
	_scheduled = True
	singleShotSafe(0, _drain)


def _adoptFromWorker() -> None:
	items, _fromWorker[:] = list(_fromWorker), []
	dispose(*items)


def dispose(*items: Optional[QGraphicsItem]) -> None:
	"""Retire ``items``: out of the scene now, freed on the next event-loop turn.

	Use it instead of ``scene.removeItem(item)`` wherever the caller does not
	keep ``item`` alive of its own accord: a Python-owned item's C++ object is
	deleted the moment the last reference goes, which must not happen inside a
	paint pass.
	"""
	pending = [item for item in items if item is not None]
	if not pending:
		return
	if not isMainThread():
		# Scene items may only be touched on the GUI thread (see
		# ``shared.callOnMainThread``); hold these, never dereference them here.
		utilLog.warning(f'dispose() called off the GUI thread for {len(pending)} item(s); queueing')
		_fromWorker.extend(pending)
		callOnMainThread(_adoptFromWorker)
		return
	for item in pending:
		_detach(item)
		_queue.append(item)
	_schedule()


#: True once the application is going: no view may paint, whatever re-enabled its updates or queued a request first.
quitting = False


def beginQuit() -> None:
	"""Called as early as the quit starts (terminate signal, last window closing, `aboutToQuit`): paints stop at once, in the Python
	`paintEvent` of the view and in the Quick board's sync, before anything else in the quit can pump events."""
	global quitting
	quitting = True


def detachView(view) -> None:
	"""Take the scene off ``view``, so a paint during teardown cannot reach an item.

	Qt paints what the view holds; an item freed by the interpreter while the
	view still looks at its scene is the SIGSEGV at shutdown. The scene and its
	items stay exactly as they were - only the view stops looking at them (it
	never owned the scene, so nothing is deleted here).
	"""
	beginQuit()
	if not isMainThread() or view is None:
		return
	try:
		# No repaint may be delivered from here on: `closeChildren` blocks the GUI thread for up to 3 s next, and the update request
		# that waited meanwhile painted into a view with no scene (the SIGSEGV in `QGraphicsView::paintEvent` found in every
		# shutdown crash dump of 12-22).
		view.setUpdatesEnabled(False)
		view.viewport().setUpdatesEnabled(False)
		window = view.window()
		if window is not None:
			window.setUpdatesEnabled(False)
		if view.scene() is not None:
			view.setScene(None)
	except RuntimeError:
		pass
