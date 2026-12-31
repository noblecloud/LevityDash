"""The live values behind an interpolated text item (`lib/text_template.py`).

`LiveTemplate` opens one `openValueSource` per field, keeps the last value each
one delivered, and renders the words when any of them changes. A field with no
value (a cleared key, an expression over missing inputs) makes `render` return
None, which the text item uses to hide and let a switch try its next clause.
It also reports the oldest reading time among the template's keys, so a stale
source can be marked rather than stated as current.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.plugins.expressions import Expression, ExpressionError
from LevityDash.lib.stateful import Binding
from LevityDash.lib.text_template import Template
from LevityDash.lib.valuesource import openValueSource, readingTime
from qolkit import Unset

__all__ = ['LiveTemplate']

log = LevityPluginLog.getChild('LiveText')


class LiveTemplate:
	"""A Template with a binding for each field's source.

	`open()` binds (a panel calls it when it enters a scene); `close()` releases
	the bindings and their computed-key leases. While closed, `render()` sees no
	values and returns None.
	"""

	def __init__(self, template: Template, onChange=None):
		self.template = template
		self._onChange = onChange
		self._values: Dict[str, Any] = {}
		self._bindings: Dict[str, Binding] = {}
		self._keyCache: Optional[List] = None
		self._opening = False
		self._changedWhileOpening = False

	@property
	def live(self) -> bool:
		return bool(self._bindings)

	@property
	def keys(self) -> List:
		"""Every key the fields read (a key's plain name, or an expression's inputs)."""
		if self._keyCache is None:
			found = []
			for field in self.template.fields:
				try:
					expression = Expression.parse(field.source)
				except (ExpressionError, Exception):
					continue
				for key in expression.inputKeys:
					if key not in found:
						found.append(key)
			self._keyCache = found
		return list(self._keyCache)

	def open(self) -> None:
		if self._bindings:
			return
		self._opening = True
		self._changedWhileOpening = False
		try:
			for source in self.template.sources:
				value_source = openValueSource(source, f'text field {source!r}', 'the text hides until it has a value')
				if value_source is None:
					self._values[source] = None
					continue
				self._bindings[source] = Binding(value_source, lambda value, source=source: self._set(source, value))
		finally:
			self._opening = False
		if self._changedWhileOpening and self._onChange is not None:
			self._changedWhileOpening = False
			self._onChange()

	def close(self) -> None:
		for binding in self._bindings.values():
			binding.unlink()
		self._bindings.clear()
		self._values.clear()

	def set_on_change(self, callback) -> None:
		self._onChange = callback

	def _set(self, source: str, value: Any) -> None:
		if value is Unset:
			return
		self._values[source] = None if value is None else value
		if self._opening:
			self._changedWhileOpening = True
			return
		if self._onChange is not None:
			self._onChange()

	def render(self, now: Optional[datetime] = None, zone: Any = None) -> Optional[str]:
		"""The words now, or None when a field has no value (or the template is closed)."""
		if not self._bindings:
			return None
		values = self._values

		def resolve(source: str):
			return values.get(source)

		return self.template.render(resolve, now=now, zone=zone)

	def stale(self, stale_after: float, now: Optional[datetime] = None) -> Optional[datetime]:
		"""The oldest reading time among the template's keys when it is older than `stale_after` seconds, else None."""
		if stale_after is None or not self._bindings:
			return None
		from LevityDash.lib.utils import shared
		now = now or shared.now()
		oldest: Optional[datetime] = None
		for key in self.keys:
			stamp = readingTime(key)
			if stamp is None:
				continue
			if stamp.tzinfo is None and now.tzinfo is not None:
				stamp = stamp.replace(tzinfo=now.tzinfo)
			try:
				age = (now - stamp).total_seconds()
			except TypeError:
				continue
			if age > stale_after and (oldest is None or stamp < oldest):
				oldest = stamp
		return oldest
