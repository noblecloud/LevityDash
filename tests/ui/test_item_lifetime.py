"""An item leaves the scene at once, but is freed only when the event loop turns.

``QGraphicsItem`` is not a ``QObject``: there is no ``deleteLater()``, and Python
deletes the C++ item the moment the last reference goes. ``QGraphicsView::
paintEvent`` holds the items it is drawing as raw pointers for the whole pass, so
an item freed from inside a ``paint``/``boundingRect`` callback - a realtime
display rebuilding its labels, a graph swapping a plot - is freed while the pass
is still walking it. That is the SIGSEGV in ``QGraphicsRectItemWrapper::
boundingRect`` → ``Sbk_GetPyOverride``: shiboken looks the Python override up on
a wrapper that no longer exists.

``Panel.delete()`` and the other teardown paths therefore hand their items to
``itemLifetime.dispose``, which removes them from the scene immediately and
holds the last reference until the next event-loop turn. These tests pin that
contract, because the crash itself needs a full dashboard render and a timing
window (about one run in sixty) to reproduce.
"""
import weakref

import shiboken6
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QGraphicsRectItem

from tests.conftest import pump
from LevityDash.lib.ui.frontends.PySide import itemLifetime
from LevityDash.lib.ui.frontends.PySide.Modules import Panel


class _Marker(QGraphicsRectItem):
	"""A plain item with a Python override - the shape every Panel has to Qt."""

	def __init__(self, rect: QRectF = None):
		super().__init__(rect or QRectF(0, 0, 20, 20))
		self.painted = 0

	def boundingRect(self):
		return super().boundingRect()

	def paint(self, painter, option, widget=None):
		self.painted += 1
		super().paint(painter, option, widget)


def _render(scene, rect: QRectF) -> None:
	"""Paint the scene the way the view does, into a throwaway image."""
	image = QImage(rect.size().toSize(), QImage.Format.Format_ARGB32)
	image.fill(0)
	painter = QPainter(image)
	scene.render(painter, QRectF(image.rect()), rect)
	painter.end()


def test_dispose_takes_the_item_out_of_the_scene_at_once(dashboard):
	item = _Marker()
	dashboard.scene.addItem(item)
	assert item.scene() is dashboard.scene

	itemLifetime.dispose(item)

	assert item.scene() is None, 'a disposed item must not be paintable a moment later'


def test_dispose_holds_the_item_until_the_event_loop_turns(dashboard):
	item = _Marker()
	dashboard.scene.addItem(item)
	reference = weakref.ref(item)

	itemLifetime.dispose(item)

	assert reference() is not None, 'dispose() must not free the item inside the call that disposes it'
	assert shiboken6.isValid(item), 'the C++ item is still alive when dispose() returns'
	del item

	pump(dashboard.app, 0.1)

	assert reference() is None, 'the next event-loop turn is when the item is freed'


def test_disposing_from_inside_a_paint_keeps_the_item_until_the_pass_ends(dashboard):
	"""The realtime/graph rebuild case: a paint callback drops another item."""
	scene = dashboard.scene
	held = {'victim': _Marker(QRectF(0, 0, 60, 60))}
	victim = held['victim']
	scene.addItem(victim)
	reference = weakref.ref(victim)
	observed = []

	class _Disposer(_Marker):
		def paint(self, painter, option, widget=None):
			itemLifetime.dispose(held['victim'])
			observed.append(victim.scene() is None and shiboken6.isValid(victim))
			super().paint(painter, option, widget)

	probe = _Disposer(QRectF(0, 0, 60, 60))
	scene.addItem(probe)
	try:
		_render(scene, QRectF(0, 0, 200, 200))
	finally:
		scene.removeItem(probe)

	assert observed, 'the probe never painted, so the hazard was not exercised'
	assert all(observed), 'the disposed item stayed paintable or died inside the paint pass'

	# Drop the one reference that kept it alive for the assertions and let the
	# queue drain: that is the only point at which it may be freed.
	held.clear()
	del victim
	pump(dashboard.app, 0.1)
	assert reference() is None


def test_an_item_reclaimed_in_the_same_call_is_not_freed(dashboard):
	"""``Figure.removeItem`` is followed at once by the setter that reparents the plot."""
	scene = dashboard.scene
	item = _Marker()
	scene.addItem(item)

	itemLifetime.dispose(item)  # what Figure.removeItem does...
	scene.addItem(item)         # ...and the figure setter undoes, in the same call

	pump(dashboard.app, 0.1)

	assert item.scene() is scene, 'an item put back before the loop turned must survive'
	assert shiboken6.isValid(item)
	scene.removeItem(item)


def test_deleting_a_panel_leaves_none_of_its_children_in_the_scene(dashboard):
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '20%', 'height': '20%'})
	sandbox.state = {'items': [
		{'type': 'group', 'name': 'kid', 'geometry': {'x': '0%', 'y': '0%', 'width': '50%', 'height': '50%'}},
	]}
	pump(dashboard.app, 0.2)
	children = sandbox.childItems()
	assert children, 'the sandbox did not build its child'

	sandbox.delete()

	assert sandbox.scene() is None
	for child in children:
		assert child.scene() is None, f'{type(child).__name__} is still in the scene after its parent was deleted'

	pump(dashboard.app, 0.1)
	# Nothing left to paint, and painting anyway must be clean.
	_render(dashboard.scene, QRectF(0, 0, 200, 200))


def test_a_paint_after_detach_view_is_harmless(dashboard):
	"""Quitting detaches the view, then blocks the GUI thread (closeChildren, up to 3 s); the repaint that waited meanwhile used to reach
	`QGraphicsView::paintEvent` on a view with no scene, which is the SIGSEGV in every shutdown crash dump of 12-22. After `detachView`
	the view and its window take no updates, and a paint event that still arrives draws nothing."""
	from PySide6.QtCore import QRect
	from PySide6.QtGui import QPaintEvent
	view, scene, app = dashboard.view, dashboard.scene, dashboard.app
	window = view.window()
	try:
		itemLifetime.detachView(view)
		assert view.scene() is None
		assert not view.updatesEnabled() and not view.viewport().updatesEnabled() and not window.updatesEnabled()
		assert type(view).paintEvent(view, QPaintEvent(QRect(0, 0, 40, 40))) is None   # the guard: nothing painted, nothing raised
		view.viewport().update()
		window.update()
		pump(app, 0.3)
		assert view.grab().width() > 0   # an explicit grab of a detached view does not crash either
	finally:
		window.setUpdatesEnabled(True)
		view.setUpdatesEnabled(True)
		view.viewport().setUpdatesEnabled(True)
		view.setScene(scene)
		pump(app, 0.2)
