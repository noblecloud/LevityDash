"""A Quick board stand-in for the sprite-path tests: records `setSprite` / `dropSprite` calls and maps through the real view."""
from types import SimpleNamespace


class FakeSpriteBoard:
	sprites = True

	def __init__(self, view):
		self.view = view
		self.calls = []
		self.dropped = []

	def setSprite(self, key, atlas, cols, rows, frames, fps, rect, opacity, shown, cell=(1.0, 1.0), offsets=()):
		self.calls.append(SimpleNamespace(key=key, atlas=atlas, cols=cols, rows=rows, frames=frames, fps=fps, rect=rect,
		                                  opacity=opacity, shown=shown, cell=cell, offsets=list(offsets)))
		return None

	def dropSprite(self, key):
		self.dropped.append(key)

	def uploads(self, key):
		return [call for call in self.calls if call.key == key and call.atlas is not None]

	def latest(self, key):
		rows = [call for call in self.calls if call.key == key]
		return rows[-1] if rows else None
