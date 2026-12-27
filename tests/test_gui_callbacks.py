"""`observation._onGuiThread`: callbacks handed over by a pool thread run on the GUI thread, in order, one per turn."""
import threading

from PySide6.QtCore import QCoreApplication, QThread, QTimer
from PySide6.QtWidgets import QApplication

from LevityDash.lib.plugins import observation


def test_callbacks_from_a_worker_run_on_the_gui_thread_in_order():
	app = QApplication.instance() or QApplication([])
	seen = []
	turns = []

	def make(n):
		def callback():
			seen.append((n, QThread.currentThread() is app.thread()))
			if n == 1:
				raise RuntimeError('one bad callback must not stop the rest')
		return callback

	def worker():
		for n in range(4):
			observation._onGuiThread(make(n), f'callback {n}')

	thread = threading.Thread(target=worker)
	thread.start()
	thread.join()
	for _ in range(200):
		QCoreApplication.processEvents()
		if len(seen) == 4:
			break
	assert seen == [(0, True), (1, True), (2, True), (3, True)]
