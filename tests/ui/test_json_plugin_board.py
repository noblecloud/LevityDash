"""A key that exists only in `JSON.toml` shows on a board, in its unit, with its title, and empties when the answer loses it."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from LevityDash import LevityDashboard
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Realtime import Realtime


@pytest.fixture
def nas():
	answer = {'disks': [{'name': 'root', 'watts': 41}]}

	class Handler(BaseHTTPRequestHandler):
		def do_GET(self):
			body = json.dumps(answer).encode()
			self.send_response(200)
			self.send_header('Content-Length', str(len(body)))
			self.end_headers()
			self.wfile.write(body)

		def log_message(self, *args):
			pass

	server = HTTPServer(('127.0.0.1', 0), Handler)
	threading.Thread(target=server.serve_forever, daemon=True).start()
	yield f'http://127.0.0.1:{server.server_port}/status', answer
	server.shutdown()
	server.server_close()


def test_a_mapped_key_on_a_board(dashboard, nas):
	url, answer = nas
	plugin = LevityDashboard.plugins['JSON']
	path = Path(getattr(plugin.config.path, 'path', plugin.config.path))
	before = path.read_text()
	path.write_text(f'[plugin]\nenabled = true\n[sources.nas]\nurl = "{url}"\ninterval = 1\n[sources.nas.keys]\n'
		'"nas.disk.power" = { path = "disks[name=root].watts", unit = "W", title = "Disk power" }\n')
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '30%', 'height': '30%'})
	# The board is there before the key is: nothing knows `nas.disk.power` until the plugin has started.
	sandbox.state = {'items': [{'type': 'realtime.text', 'key': 'nas.disk.power', 'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}}]}
	try:
		plugin.start()
		item = next(c for c in sandbox.childPanels if isinstance(c, Realtime))
		dashboard.wait_until(lambda: item.display.valueTextBox.textBox.text.startswith('41'), timeout=10, message='the reading shows')
		assert plugin['nas.disk.power'].title == 'Disk power'
		answer['disks'][0]['watts'] = 1200
		dashboard.wait_until(lambda: '1' in item.display.valueTextBox.textBox.text and '41' not in item.display.valueTextBox.textBox.text, timeout=10, message='the next one too')
		answer['disks'].clear()
		dashboard.wait_until(lambda: item.display.valueTextBox.textBox.text == '-', timeout=10, message='it empties')
	finally:
		plugin.stop()
		dashboard.wait_until(lambda: not plugin.running)
		path.write_text(before)
		sandbox.delete()
