"""Dev only: names the code that changes the scene while it is being painted.

Qt walks an array of item pointers while it paints, and an item that is deleted, re-parented or has its geometry changed from inside
another item's `paint()` can leave a null or stale entry in it (the lev segfaults: `QGraphicsView::paintEvent` reading address 4).
`install()` wraps `QGraphicsScene.render` and the view's `paintEvent`, sets a flag while they run, and wraps the item methods that
change the scene so that a call made inside a paint is logged once per call site with its stack. `LEVITY_PAINT_GUARD=1`
installs it in the app (`PySide/__init__.py`), `report()` returns what was seen.
"""
from __future__ import annotations

import traceback

from PySide6.QtWidgets import QGraphicsItem, QGraphicsScene

depth = 0
seen: dict = {}
METHODS = ('prepareGeometryChange', 'setParentItem', 'setPos', 'setVisible', 'setScale', 'setRotation', 'setTransform', 'setZValue', 'setFlag', 'setFlags',
           'setOpacity', 'setGraphicsEffect', 'setEnabled', 'setTransformOriginPoint', 'stackBefore', 'setGroup')


def _wrap(owner, name, label=None):
	original = getattr(owner, name)

	def wrapper(self, *args, **kwargs):
		if depth:
			stack = traceback.extract_stack(limit=9)[:-1]
			key = (name, tuple((f.filename, f.lineno) for f in stack[-3:]))
			if key not in seen:
				seen[key] = ''.join(traceback.format_list(stack))
				print(f'PAINT-GUARD {label or owner.__name__}.{name} called while painting {type(self).__name__}\n{seen[key]}', flush=True)
		return original(self, *args, **kwargs)
	wrapper.__name__ = name
	setattr(owner, name, wrapper)


def _around(owner, name):
	original = getattr(owner, name)

	def wrapper(self, *args, **kwargs):
		global depth
		depth += 1
		try:
			return original(self, *args, **kwargs)
		finally:
			depth -= 1
	wrapper.__name__ = name
	setattr(owner, name, wrapper)


def install(view=None) -> None:
	for name in METHODS:
		if hasattr(QGraphicsItem, name):
			_wrap(QGraphicsItem, name)
	_wrap(QGraphicsScene, 'removeItem')
	_wrap(QGraphicsScene, 'addItem')
	_around(QGraphicsScene, 'render')
	if view is not None:
		_around(type(view), 'paintEvent')


def report() -> str:
	return '\n'.join(f'{k[0]}: {v}' for k, v in seen.items())
