"""RemoteConnection batches received 'update' messages: the ones that arrive together land together, and a burst that
follows a flush waits out the interval, and a key that moved twice is applied once, as its newest value."""
import os
import time

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from LevityDash.lib.wire import remote
from LevityDash.lib.wire.remote import RemoteConnection
from PySide6.QtWidgets import QApplication


def _message(source: str, **values) -> dict:
	return {'type': 'update', 'source': {'name': source}, 'updates': dict(values)}


def _pump(app, pred, timeout=5.0):
	end = time.monotonic() + timeout
	while time.monotonic() < end and not pred():
		app.processEvents()
		time.sleep(0.005)
	return pred()


def test_updates_coalesce(monkeypatch):
	monkeypatch.setenv('LEVITY_WIRE_BATCH', '0.3')
	app = QApplication.instance()
	connection = RemoteConnection(type('D', (), {'update': lambda *a, **k: None})(), 'ws://127.0.0.1:9/none')
	seen = []
	connection._frontend.handle_message = seen.append
	assert _pump(app, lambda: connection._loop is not None)
	loop = connection._loop
	done = []

	def feed():
		connection._on_message(_message('a', k1=1))
		connection._on_message(_message('a', k1=2, k2=1))
		connection._on_message(_message('a', k1=3))  # k1 moved twice: one application, newest value
		connection._on_message(_message('b', k9=9))

	loop.call_soon_threadsafe(feed)
	assert _pump(app, lambda: len(seen) >= 2, 5.0)
	assert {m['source']['name']: m['updates'] for m in seen} == {'a': {'k1': 3, 'k2': 1}, 'b': {'k9': 9}}
	# a later burst waits out the interval, then lands as one
	seen.clear()
	start = time.monotonic()
	loop.call_soon_threadsafe(lambda: (connection._on_message(_message('a', k1=4)), connection._on_message(_message('a', k1=5))))
	assert _pump(app, lambda: len(seen) >= 1, 5.0)
	assert seen[0]['updates'] == {'k1': 5} and len(seen) == 1
	assert time.monotonic() - start >= 0.2
	connection._stop.set()


def test_batching_off(monkeypatch):
	monkeypatch.setenv('LEVITY_WIRE_BATCH', '0')
	assert remote._batchInterval() == 0.0
