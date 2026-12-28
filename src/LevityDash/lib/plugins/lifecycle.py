"""The ``start()``/``stop()`` shape every plugin that runs a loop needs.

It runs a task on a dedicated event loop in an executor thread, waits on ``self.future``, then tears the loop
*and the future* down so the next ``start()`` is fresh. The missing ``del self.future`` in the copies this replaced
was a real bug (a plugin stopped once could never start again for the rest of the process's life); having one
implementation means it cannot be half-fixed in four places. See ``tests/plugins/test_plugin_lifecycle.py``.
"""
import asyncio
from typing import Callable, Optional

from LevityDash.lib.plugins.plugin import Plugin

__all__ = ['LifecyclePlugin']


class LifecyclePlugin(Plugin):
	"""A ``Plugin`` with the standard run-a-loop-in-a-thread lifecycle.

	Subclasses implement ``onStart``/``onStop`` (both optional, both async)
	and get ``start``/``stop``/``asyncStart``/``asyncStop``/``running`` for
	free. The ordering guarantees callers depend on:

	- ``start()`` on an already-running plugin is a no-op, not a second loop.
	- ``stop()`` resolves ``future``, which releases the ``await`` inside the
	  bootstrap thread, which then deletes **both** ``loop`` and ``future``.
	- After a full stop, ``start()`` works again. Deleting ``loop`` without
	  ``future`` is the specific bug this class exists to make unrepeatable:
	  ``future`` is a ``cached_property`` and a resolved Future stays resolved,
	  so the next ``await self.future`` returns instantly and the plugin
	  shuts itself down the moment it starts.
	"""

	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		self._running = False
		self._task = None

	# -- subclass hooks ------------------------------------------------------

	async def onStart(self) -> None:
		"""Bring the plugin up. Runs on ``self.loop``, before it starts waiting."""

	async def onStop(self) -> None:
		"""Tear the plugin down. Runs while the loop is still alive."""

	# What a base class built on this one adds around the hooks above, so that a plugin overriding `onStart` never has
	# to call `super()` to keep the base class working.

	async def _bringUp(self) -> None:
		await self.onStart()

	async def _tearDown(self) -> None:
		await self.onStop()

	# -- lifecycle -----------------------------------------------------------

	@property
	def running(self) -> bool:
		return self._running

	def start(self):
		if self._running:
			self.pluginLog.info(f'{self.name}: already running')
			return self

		self.pluginLog.info(f'{self.name}: starting')

		async def async_bootstrap():
			try:
				await self._bringUp()
			except Exception as e:
				self.pluginLog.error(f'{self.name}: failed to start: {e}')
				self.pluginLog.exception(e)
				return
			self._running = True
			self.pluginLog.info(f'{self.name}: started')
			await self.future
			self.pluginLog.info(f'{self.name}: starting shutdown')

		def bootstrap():
			self._task = async_bootstrap()
			self.loop.run_until_complete(self._task)
			self._running = False
			# Both must go. `loop` alone leaves a resolved `future` cached,
			# and every later start() then returns instantly - see the class
			# docstring and tests/plugins/test_plugin_lifecycle.py.
			del self.loop
			del self.future
			self.pluginLog.info(f'{self.name}: shutdown complete')

		self.loop.run_in_executor(None, bootstrap)
		return self

	async def asyncStart(self):
		self.loop.call_soon(self.start)

	def stop(self, callback: Optional[Callable] = None):
		if not self._running:
			self.pluginLog.info(f'{self.name}: not running')
			return
		self.pluginLog.info(f'{self.name}: stopping')
		asyncio.run_coroutine_threadsafe(self.asyncStop(), self.loop)
		if callback is not None:
			callback()

	async def asyncStop(self):
		self._running = False
		try:
			await self._tearDown()
		except Exception as e:
			self.pluginLog.error(f'{self.name}: error during shutdown: {e}')
		# Resolving future releases the `await` in async_bootstrap, which lets
		# the bootstrap thread run its teardown. Guarded because stop() can
		# race with a shutdown already in flight.
		if not self.future.done():
			self.future.set_result(True)
		self.pluginLog.info(f'{self.name}: stopped')
