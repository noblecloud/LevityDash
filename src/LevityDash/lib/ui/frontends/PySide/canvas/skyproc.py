"""The cloud pass in a process of its own (`[Sky] sky-process = true`, or `LEVITY_SKY_PROCESS=1`).

The raymarch of the clouds is one GPU pass at `clouds-scale` of the window, once every `1 / clouds-fps` seconds, but
the app's main thread waited for it (`QRhi::endOffscreenFrame`, about half of the main thread's samples on the 2014
wall). Here a child draws it instead and hands back a finished picture, so the main thread only uploads an image.

Run as a script (``python -P skyproc.py SHADER.qsb``): it imports PySide6 and the standard library and nothing from
LevityDash, so it starts without building the app's config. `SkyProcess` (parent side) lives in this file too.

Wire format, both ways: a 4 byte big-endian length, that many bytes of JSON, then ``header['n']`` raw bytes.
Request: ``{w, h, d1, d2, d3, d4, ground: bool, n}`` and, if ``ground``, the ground (`RGBA8888_Premultiplied`, w x h)
which the child keeps for the next requests. Reply: ``{ok, w, h, n}`` and the frame (`RGBA8888_Premultiplied`).
"""
import json
import queue
import struct
import subprocess
import sys
import threading
import time


def _read(stream, count: int) -> bytes:
	data = bytearray()
	while len(data) < count:
		chunk = stream.read(count - len(data))
		if not chunk:
			raise EOFError
		data += chunk
	return bytes(data)


def _pack(header: dict, payload: bytes = b'') -> bytes:
	body = json.dumps(dict(header, n=len(payload))).encode()
	return struct.pack('>I', len(body)) + body + payload


def _send(stream, header: dict, payload: bytes = b'') -> None:
	stream.write(_pack(header, payload))
	stream.flush()


def _recv(stream):
	(size,) = struct.unpack('>I', _read(stream, 4))
	header = json.loads(_read(stream, size))
	return header, _read(stream, header['n']) if header['n'] else b''


# -- the child ---------------------------------------------------------------------------------------------------

def serve(shader: str) -> int:
	import os
	os.environ.setdefault('QT_SCALE_FACTOR', '1')
	os.environ.setdefault('QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM', '1')  # no Dock icon for a helper
	from PySide6.QtCanvasPainter import QCanvasCustomBrush, QCanvasPainterWidget
	from PySide6.QtCore import QObject, QRectF, Qt, Signal
	from PySide6.QtGui import QImage, QVector4D
	from PySide6.QtWidgets import QApplication

	stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
	sys.stdout = sys.stderr  # nothing stray may reach the pipe

	class Renderer(QCanvasPainterWidget):
		def __init__(self):
			super().__init__()
			self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus)
			self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
			self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
			self.brush = QCanvasCustomBrush()
			self.brush.setFragmentShader(shader)
			self.ground = None  # QImage
			self.groundId = None
			self.groundNew = False
			self.data = None

		def paint(self, painter):
			w, h = self.width(), self.height()
			rect = QRectF(0, 0, w, h)
			if self.groundNew and self.ground is not None:
				if self.groundId is not None:
					painter.removeImage(self.groundId)
				self.groundId = painter.addImage(self.ground)
				self.groundNew = False
			painter.resetTransform()
			painter.setGlobalAlpha(1.0)
			if self.groundId is not None:
				painter.drawImage(self.groundId, rect)
			if self.data is not None:
				self.brush.setData1(QVector4D(*self.data[0]))
				self.brush.setData2(QVector4D(*self.data[1]))
				self.brush.setData3(QVector4D(*self.data[2]))
				self.brush.setData4(QVector4D(*self.data[3]))
				painter.setFillStyle(self.brush)
				painter.fillRect(rect)

	class Inbox(QObject):
		request = Signal(object, object)
		closed = Signal()

	app = QApplication(sys.argv[:1])
	renderer = Renderer()
	inbox = Inbox()
	renderer.move(-30000, -30000)
	renderer.resize(64, 64)
	renderer.show()

	def handle(header, payload):
		w, h = header['w'], header['h']
		if (renderer.width(), renderer.height()) != (w, h):
			renderer.setFixedSize(w, h)
		if header.get('ground'):
			renderer.ground = QImage(payload, w, h, w * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()
			renderer.groundNew = True
		renderer.data = (header['d1'], header['d2'], header['d3'], header['d4'])
		renderer.update()
		image = renderer.grabFramebuffer().convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
		if image.width() != w or image.height() != h:
			image = image.scaled(w, h)
		_send(stdout, {'ok': True, 'w': w, 'h': h}, bytes(image.constBits())[:w * h * 4])

	inbox.request.connect(handle)
	inbox.closed.connect(app.quit)

	def reader():
		try:
			while True:
				header, payload = _recv(stdin)
				inbox.request.emit(header, payload)
		except Exception:  # noqa: BLE001 - the parent went away
			inbox.closed.emit()

	_send(stdout, {'ok': True, 'ready': True})
	threading.Thread(target=reader, daemon=True).start()
	app.exec()
	return 0


# -- the parent --------------------------------------------------------------------------------------------------

class SkyProcess:
	"""The child, as the sky layer sees it: `request(...)` never waits, and a finished frame calls `on_frame(QImage)` on
	the GUI thread. `on_dead()` fires once if the child exits or stops answering."""

	TIMEOUT = 60.0

	def __init__(self, on_frame, on_dead, shader: str):
		import os
		from PySide6.QtCore import QObject, Signal

		class Bridge(QObject):
			frame = Signal(object)
			dead = Signal()

		self.bridge = Bridge()  # made on the GUI thread: its signals reach the GUI thread
		self.bridge.frame.connect(on_frame)
		self.bridge.dead.connect(on_dead)
		self.ready = False
		self.busy = False
		self.sentAt = 0.0
		self._alive = True
		self._lock = threading.Lock()
		self._outbox = queue.Queue()
		env = dict(os.environ, QT_SCALE_FACTOR='1')
		env.pop('LEVITY_SKY_PROCESS', None)
		self.process = subprocess.Popen([sys.executable, '-P', __file__, shader], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
		threading.Thread(target=self._read, name='sky-process', daemon=True).start()
		threading.Thread(target=self._write, name='sky-process-out', daemon=True).start()

	def _write(self):
		"""Every write to the child happens here: a pipe holds 64 KB, and a picture is more, so a write waits for the child to
		read it (a child busy drawing, or still compiling its shader, reads late). On the GUI thread that wait was the
		board freezing for seconds (lev, 12-09)."""
		try:
			while True:
				data = self._outbox.get()
				if data is None:
					return
				self.process.stdin.write(data)
				self.process.stdin.flush()
		except Exception:  # noqa: BLE001
			self._died()

	def _read(self):
		from PySide6.QtGui import QImage
		try:
			while True:
				header, payload = _recv(self.process.stdout)
				if header.get('ready'):
					self.ready = True
					self.bridge.frame.emit(None)
					continue
				w, h = header['w'], header['h']
				image = QImage(payload, w, h, w * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()
				self.busy = False
				self.bridge.frame.emit(image)
		except Exception:  # noqa: BLE001
			pass
		self._died()

	def _died(self):
		with self._lock:
			if not self._alive:
				return
			self._alive = False
		self.ready = False
		self.bridge.dead.emit()

	def stuck(self) -> bool:
		return self.busy and time.monotonic() - self.sentAt > self.TIMEOUT

	def request(self, w: int, h: int, data, ground: bytes | None = None) -> bool:
		if not (self._alive and self.ready) or self.busy:
			return False
		header = {'w': w, 'h': h, 'd1': list(data[0]), 'd2': list(data[1]), 'd3': list(data[2]), 'd4': list(data[3]), 'ground': ground is not None}
		self.busy, self.sentAt = True, time.monotonic()
		self._outbox.put(_pack(header, ground or b''))
		return True

	def close(self):
		self._alive = False
		self._outbox.put(None)
		try:
			self.process.stdin.close()
			self.process.terminate()
		except Exception:  # noqa: BLE001
			pass


if __name__ == '__main__':
	sys.exit(serve(sys.argv[1]))
