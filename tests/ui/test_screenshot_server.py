"""The loopback screenshot server answers a PNG of the dashboard."""
import socket
import threading
import urllib.request

import time


def pump(app, seconds):
	end = time.monotonic() + seconds
	while time.monotonic() < end:
		app.processEvents()
		time.sleep(0.005)


def _free_port():
	with socket.socket() as s:
		s.bind(('127.0.0.1', 0))
		return s.getsockname()[1]


def _get(port, path, out):
	try:
		with urllib.request.urlopen(f'http://127.0.0.1:{port}{path}', timeout=15) as r:
			out.append((r.status, r.read()))
	except Exception as e:  # noqa: BLE001
		out.append((0, str(e).encode()))


def test_both_modes_answer_a_png(dashboard):
	from LevityDash.lib.ui.frontends.PySide.screenshot import start
	port = _free_port()
	server = start(dashboard.app.main_window, port)
	try:
		for path in ('/screenshot', '/screenshot?mode=window&scale=0.5'):
			out = []
			t = threading.Thread(target=_get, args=(port, path, out))
			t.start()
			while t.is_alive():
				pump(dashboard.app, 0.05)
			status, body = out[0]
			assert status == 200, body
			assert body[:8] == b'\x89PNG\r\n\x1a\n'
	finally:
		server.shutdown()


def test_graphs_answers_json(dashboard):
	import json
	from LevityDash.lib.ui.frontends.PySide.screenshot import start
	port = _free_port()
	server = start(dashboard.app.main_window, port)
	try:
		out = []
		t = threading.Thread(target=_get, args=(port, '/graphs', out))
		t.start()
		while t.is_alive():
			pump(dashboard.app, 0.05)
		status, body = out[0]
		assert status == 200, body
		graphs = json.loads(body)
		assert isinstance(graphs, list)
		for graph in graphs:
			assert 'rect' in graph and 'figures' in graph
	finally:
		server.shutdown()


def _fetch(dashboard, port, path):
	out = []
	t = threading.Thread(target=_get, args=(port, path, out))
	t.start()
	while t.is_alive():
		pump(dashboard.app, 0.02)
	return out[0]


def _size(png):
	import struct
	return struct.unpack('>II', png[16:24])


def test_scale_and_mode_options(dashboard):
	from LevityDash.lib.ui.frontends.PySide.screenshot import start
	port = _free_port()
	server = start(dashboard.app.main_window, port)
	try:
		status, one = _fetch(dashboard, port, '/screenshot?scale=1')
		status2, two = _fetch(dashboard, port, '/screenshot?scale=2')
		assert status == status2 == 200
		(w1, h1), (w2, h2) = _size(one), _size(two)
		assert abs(w2 - 2 * w1) <= 1 and abs(h2 - 2 * h1) <= 1
		full = _size(_fetch(dashboard, port, '/screenshot?mode=window')[1])
		half = _size(_fetch(dashboard, port, '/screenshot?mode=window&scale=0.5')[1])
		assert abs(half[0] - round(full[0] * 0.5)) <= 1
		assert b'400' in _fetch(dashboard, port, '/screenshot?mode=bogus')[1]
		assert b'400' in _fetch(dashboard, port, '/screenshot?scale=x')[1]
	finally:
		server.shutdown()


def test_the_gui_thread_only_paints(dashboard):
	"""The GUI thread hands back a QImage; scaling and the PNG encode are left to the request thread."""
	from PySide6.QtGui import QImage
	from LevityDash.lib.ui.frontends.PySide.screenshot import _Grabber, finish
	grabber = _Grabber(dashboard.app.main_window)
	for mode in ('scene', 'window'):
		image, left = grabber.image(mode, 0.5)
		assert isinstance(image, QImage) and not image.isNull()
		result = []
		t = threading.Thread(target=lambda: result.append(finish(image, left)))
		t.start()
		t.join(20)
		assert result and result[0][:8] == b'\x89PNG\r\n\x1a\n'
	# a second request inside the cache window repaints nothing
	first = grabber.image('scene', 1.0)[0]
	assert grabber.image('scene', 1.0)[0] is first or grabber.image('scene', 1.0)[0].cacheKey() == first.cacheKey()


def test_state_answers_json_without_a_picture(dashboard):
	import json
	from LevityDash.lib.ui.frontends.PySide.screenshot import start
	port = _free_port()
	server = start(dashboard.app.main_window, port)
	try:
		out = []
		t = threading.Thread(target=_get, args=(port, '/state', out))
		t.start()
		while t.is_alive():
			pump(dashboard.app, 0.05)
		status, body = out[0]
		assert status == 200, body
		state = json.loads(body)
		assert isinstance(state['bands'], list) and 'slideRunning' in state and len(state['scene']) == 4
		for band in state['bands']:
			assert 'moving' in band and all('rect' in c for c in band['cards'])
	finally:
		server.shutdown()


def test_a_grab_while_the_dashboard_loads_answers_not_ready(dashboard):
	"""Painting a scene that is being built or taken down crashed lev once (SIGSEGV in paintEvent): the port says 503 and paints nothing."""
	from LevityDash.lib.ui.frontends.PySide.screenshot import start
	window = dashboard.app.main_window
	base = window.view.scene().base
	port = _free_port()
	server = start(window, port)
	try:
		for path in ('/screenshot', '/screenshot?mode=window', '/state'):
			base.__dict__['loadingDepth'] = 1
			try:
				out = []
				t = threading.Thread(target=_get, args=(port, path, out))
				t.start()
				while t.is_alive():
					pump(dashboard.app, 0.05)
				assert out[0][0] == 0 and b'503' in out[0][1], (path, out[0])   # urllib raises on a 503
			finally:
				base.__dict__['loadingDepth'] = 0
		out = []
		t = threading.Thread(target=_get, args=(port, '/screenshot', out))
		t.start()
		while t.is_alive():
			pump(dashboard.app, 0.05)
		assert out[0][0] == 200
	finally:
		server.shutdown()
