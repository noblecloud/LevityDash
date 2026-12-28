"""A loopback screenshot server inside the frontend, for a display nobody is looking at.

``screencapture`` run over SSH cannot read another session's windows without a Screen Recording grant, so the
frontend draws its own window instead. Qt needs no OS permission to read its own pixels.

Off by default. Set this in the config, then restart::

	[Debug]
	screenshot-port = 8671

``GET http://127.0.0.1:<port>/screenshot`` answers a PNG. Options: ``?mode=scene`` (default, ``QGraphicsScene.render``,
no GL context involved; glow effects come out flat; on the Quick board a scale above 1 is a grab of the whole Quick window instead, with the sky and the glass) or ``?mode=window`` (the real window, ``QWidget.grab``);
``?scale=`` (0.1 to 4, default 1). In a multi-window workspace, ``?window=`` picks the window: its id, or its
position counting from 1 (``?window=2``). Window N of the file serves on ``port + N - 1`` and the first window's
server forwards to it, so one port answers for every window. ``GET /graphs`` answers JSON about every graph in the window as the running process computed it
(rects, margins, each figure's value range and plot data, the scene transform): what to read when a graph draws somewhere
a screenshot says it should not. ``GET /health`` answers 200. The server binds 127.0.0.1 only; reach it from another
machine with ``ssh host curl -s localhost:<port>/screenshot > out.png``.
"""
import json
from concurrent.futures import Future
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from time import monotonic
from urllib.error import URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import urlopen

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QBuffer, QByteArray, QObject, QRectF, Qt, Signal, Slot
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication


class NotReady(Exception):
	"""The scene is being built or taken down: the port answers 503 and the caller asks again."""


class NotReady(Exception):
	"""The scene is being built or taken down: the port answers 503 and the caller asks again."""


def encodePng(image: QImage) -> bytes:
	"""PNG bytes of ``image``. Pure ``QImage`` work, so it runs on the request thread and never holds up the GUI."""
	data = QByteArray()
	buffer = QBuffer(data)
	buffer.open(QBuffer.OpenModeFlag.WriteOnly)
	image.save(buffer, 'PNG')
	buffer.close()
	return bytes(data)


class _Grabber(QObject):
	"""Lives on the GUI thread; a request thread hands it a ``Future`` and waits on that.

	The GUI thread only does what needs the scene: ``QGraphicsScene.render`` or ``QWidget.grab`` into a ``QImage``. Scaling
	to the requested size and the PNG encode (the larger part of the cost on a Retina window: 160 ms for 2880x1800) happen on
	the request thread, since a ``QImage`` handed over and no longer touched here is safe there. A grab at most ``CACHE_S``
	old answers a request again without painting (a burst of requests, or two clients polling together).
	"""
	requested = Signal(object)
	CACHE_S = 1.0

	def __init__(self, window):
		super().__init__()
		self.window = window
		self._cache: dict = {}
		self.requested.connect(self._grab, Qt.ConnectionType.QueuedConnection)
		app = QApplication.instance()
		if app is not None:
			app.aboutToQuit.connect(lambda: self.__dict__.__setitem__('quitting', True))

	def notReady(self) -> str | None:
		"""Why a picture cannot be made now, or None: the scene is being built (a load or reload) or taken down (quit), or the window is not there.
		Painting then walks items that are half made or gone (lev 12-24: SIGSEGV in QGraphicsView::paintEvent, a window grab a minute after start)."""
		app = QApplication.instance()
		if app is None or app.closingDown() or self.__dict__.get('quitting'):
			return 'the app is quitting'
		try:
			scene = self.window.view.scene()
			base = getattr(scene, 'base', None)
			if base is None:
				return 'the dashboard is not built yet'
			if base.__dict__.get('loadingDepth', 0):
				return 'the dashboard is loading'
		except RuntimeError:
			return 'the window is gone'
		return None

	@Slot(object)
	def _grab(self, job):
		future, mode, scale = job
		if mode != 'graphs' and (why := self.notReady()) is not None:
			future.set_exception(NotReady(why))
			return
		quick = getattr(self.window, 'quickGlass', None)
		if mode not in ('graphs', 'state') and quick is not None and getattr(quick, 'isHost', False):
			self._grabQuick(quick, future, mode, scale)
			return
		try:
			future.set_result(self.graphs() if mode == 'graphs' else self.state() if mode == 'state' else self.image(mode, scale))
		except Exception as e:  # noqa: BLE001 - the caller reports it as a 500
			future.set_exception(e)

	def _grabQuick(self, quick, future, mode: str, scale: float) -> None:
		"""The Quick board is one window and its picture is the whole screenshot. It is taken by the window's own asynchronous grab, so a
		render thread that is busy (or stuck) can never hold the GUI thread: the request gets an error after a few seconds instead."""
		now = monotonic()
		key = (mode, scale)
		cached = self._cache.get(key)
		if cached is not None and now - cached[0] < self.CACHE_S:
			future.set_result((cached[1], cached[2]))
			return

		if mode != 'window' and scale <= 1.0 and hasattr(quick, 'sceneImage'):
			# the cheap one, for a caller that asks often (the timelapse's card-row check): the items drawn on the GUI thread, nothing for the
			# render thread to do. A bigger scale, or mode=window, is the finished picture (sky, glass) and takes the grab below.
			def shot(image):
				if image is None:
					future.set_exception(RuntimeError('no picture'))
					return
				self._cache[key] = (monotonic(), image, 1.0)
				future.set_result((image, 1.0))
			quick.sceneImageAsync(scale, shot)
			return

		factor = min(1.0, scale) if mode == 'window' else 1.0   # a small picture is made small where it is drawn

		def done(image, error):
			if image is None or image.isNull():
				future.set_exception(RuntimeError(error or 'no picture'))
				return
			image = image.convertToFormat(QImage.Format.Format_RGB32)
			left = scale * (quick.quick.width() * quick.quick.devicePixelRatio()) / max(1, image.width())   # whatever size the grab running at the time had
			if mode != 'window':   # the scene's own size times the scale (a whole-dashboard picture)
				rect = self.window.view.scene().sceneRect()
				image = image.scaled((rect.size() * scale).toSize(), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
				left = 1.0
			self._cache[key] = (monotonic(), image, left)
			future.set_result((image, left))
		quick.grabAsync(done, factor=factor)

	def state(self) -> bytes:
		"""What a caller that only wants to know whether the board is at rest needs, without a picture: each band's moving flag, position
		and the cards it shows (name, scene rectangle in whole pixels, visible), and whether the Quick board has a slide running."""
		from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Band import Band
		scene = self.window.view.scene()
		bands = []
		for item in scene.items():
			if isinstance(item, Band):
				cards = []
				for card in _safe(item.shown, []):
					name = _safe(lambda: card.name) or type(card).__name__
					cards.append({'name': str(name), 'rect': _rect(card.sceneBoundingRect()), 'visible': bool(card.isVisible())})
				bands.append({'name': str(_safe(lambda: item.name) or ''), 'moving': bool(item._moving), 'scrolls': bool(_safe(lambda: item.running, False)),
				              'position': _safe(lambda: round(float(item.position), 3)), 'cards': cards})
		quick = getattr(self.window, 'quickGlass', None)
		slide = getattr(quick, '_slide', None) if quick is not None else None
		return json.dumps({'bands': bands, 'quickBoard': quick is not None and getattr(quick, 'isHost', False),
		                   'slideRunning': slide is not None, 'slideHold': bool(slide and slide.get('hold')),
		                   'slideSerial': getattr(quick, '_slideSerial', None) if quick is not None else None,
		                   'scene': _rect(scene.sceneRect())}, default=str).encode()

	def graphs(self) -> bytes:
		return json.dumps(describeGraphs(self.window.view.scene()), indent=1, default=str).encode()

	def image(self, mode: str, scale: float) -> tuple:
		"""``(image, scale still to apply)`` for the request thread to finish. GUI thread only."""
		now = monotonic()
		self._cache = {k: v for k, v in self._cache.items() if now - v[0] < self.CACHE_S}
		key = (mode, scale)
		if key in self._cache:
			return self._cache[key][1], self._cache[key][2]
		if mode == 'window':
			# the real window at its device size; the scale is applied off the GUI thread
			image, left = self.window.grab().toImage(), scale
			if (quick := getattr(self.window, 'quickGlass', None)) is not None:
				if getattr(quick, 'isHost', False):
					image = quick.grab().convertToFormat(QImage.Format.Format_RGB32)   # one window: the picture is the whole thing
				else:
					image = self._overQuick(quick, image)
		else:
			from LevityDash.lib.ui.colors import theme
			scene = self.window.view.scene()
			rect = scene.sceneRect()
			image = QImage((rect.size() * scale).toSize(), QImage.Format.Format_RGB32)
			quick = getattr(self.window, 'quickGlass', None)
			if quick is not None:
				image = self._overQuick(quick, image, fill=True)   # (the Quick board's scene grab is already the finished picture)  # the ground and the glass come from the Quick window under the board
			else:
				image.fill(theme.color('background').QColor)
			if not getattr(quick, 'isHost', False):   # the Quick board's grab already has the board in it
				painter = QPainter(image)
				painter.setRenderHint(QPainter.RenderHint.Antialiasing)
				scene.render(painter, QRectF(image.rect()), rect)
				painter.end()
			left = 1.0
		self._cache[key] = (now, image, left)
		return image, left

	@staticmethod
	def _overQuick(quick, board: QImage, fill: bool = False) -> QImage:
		"""The Quick glass layer (`canvas/glassquick.py`) with ``board`` over it: a grab of the board alone has no ground or glass.
		With ``fill`` ``board`` is only the size wanted and the layer alone is returned, scaled to it."""
		layer = (quick.grab() if not fill else quick.grabScene()).convertToFormat(QImage.Format.Format_RGB32)
		if fill:
			return layer.scaled(board.size(), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
		painter = QPainter(layer)
		painter.drawImage(layer.rect(), board)
		painter.end()
		return layer

	def png(self, mode: str, scale: float) -> bytes:
		"""Everything on one thread (tests and tools that already stand on the GUI thread)."""
		return finish(*self.image(mode, scale))


def finish(image: QImage, scale: float) -> bytes:
	"""Scale a window grab and encode it. No GUI-thread state is read, so any thread may call it."""
	if scale != 1.0:
		image = image.scaledToWidth(max(1, round(image.width() * scale)), Qt.TransformationMode.SmoothTransformation)
	return encodePng(image)


def _rect(rect) -> list:
	return [round(rect.x(), 2), round(rect.y(), 2), round(rect.width(), 2), round(rect.height(), 2)]


def _safe(call, default=None):
	try:
		return call()
	except Exception as e:  # noqa: BLE001 - one field that cannot be read must not hide the others
		return f'{type(e).__name__}: {e}'


def describeGraphs(scene) -> list:
	"""What every graph of ``scene`` computed: its rect and margins, and for each figure its rect, margins, value range and plots.

	Built for the GUI thread. A field that raises is reported as the error, so the rest still comes back.
	"""
	import numpy as np
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import GraphPanel

	out = []
	for graph in scene.items():
		if not isinstance(graph, GraphPanel):
			continue
		view = scene.views()[0] if scene.views() else None
		info = {
			'name':        _safe(lambda: graph.name),
			'type':        type(graph).__name__,
			'rect':        _safe(lambda: _rect(graph.rect())),
			'scene':       _safe(lambda: _rect(graph.sceneBoundingRect())),
			'margins':     _safe(lambda: [str(m) for m in graph.margins]),
			'configured':  _safe(lambda: [str(m) for m in graph._configuredMargins] if getattr(graph, '_configuredMargins', None) else None),
			'timeframe':   _safe(lambda: [str(graph.timeframe.start), str(graph.timeframe.end)]),
			'proxyPos':    _safe(lambda: [graph.proxy.pos().x(), graph.proxy.pos().y()]),
			'view':        _safe(lambda: [view.width(), view.height(), view.devicePixelRatioF()] if view else None),
			'sceneRect':   _safe(lambda: _rect(scene.sceneRect())),
			'figures':     [],
		}
		for figure in _safe(lambda: list(graph.figures), []) or []:
			fig = {
				'name':       _safe(lambda: figure.name),
				'rect':       _safe(lambda: _rect(figure.rect())),
				'frameRect':  _safe(lambda: _rect(figure.frameRect)),
				'marginRect': _safe(lambda: _rect(figure.marginRect)),
				'pos':        _safe(lambda: [figure.pos().x(), figure.pos().y()]),
				'margins':    _safe(lambda: [str(m) for m in figure.margins]),
				'range':      _safe(lambda: [float(figure.dataValueRange.min), float(figure.dataValueRange.max)]),
				'limits':     _safe(lambda: [figure.lowerLimit, figure.upperLimit]),
				'plots':      [],
			}
			for plot in _safe(lambda: list(figure.plotData), []) or []:
				def stats():
					data = plot.data
					y = np.asarray(data[1], dtype=float)
					return {'n': int(y.size), 'min': float(np.nanmin(y)) if y.size else None, 'max': float(np.nanmax(y)) if y.size else None}
				fig['plots'].append({
					'key':     _safe(lambda: str(plot.key)),
					'data':    _safe(stats),
					'graphic': _safe(lambda: _rect(plot.graphic.sceneBoundingRect())),
				})
			info['figures'].append(fig)
		out.append(info)
	return out


def windowNumber(selector: str, ids: list) -> int | None:
	"""The 0-based place in the workspace that ``?window=`` names: a window id, or a number counting from 1."""
	if selector in ids:
		return ids.index(selector)
	if selector.isdigit() and 1 <= int(selector) <= max(len(ids), 1):
		return int(selector) - 1
	return None


def start(window, port: int, *, base: int | None = None, index: int = 0, ids: list | None = None) -> ThreadingHTTPServer:
	"""Serve ``window`` on ``127.0.0.1:port`` from a daemon thread.

	``base`` is the configured port (window 1's), ``index`` this window's place in the workspace (from 0) and
	``ids`` the window ids in file order; they let a request for another window be forwarded to its server.
	"""
	grabber = _Grabber(window)
	base = port if base is None else base
	ids = ids or []

	class Handler(BaseHTTPRequestHandler):
		def log_message(self, *args):  # silence the per-request line
			pass

		def _send(self, code: int, body: bytes, kind: str = 'text/plain'):
			self.send_response(code)
			self.send_header('Content-Type', kind)
			self.send_header('Content-Length', str(len(body)))
			self.end_headers()
			self.wfile.write(body)

		def do_GET(self):
			url = urlparse(self.path)
			from .canvas import syncstats   # who asks for pictures (`LEVITY_QUICK_SYNC_LOG`)
			if syncstats.ON:
				try:
					syncstats.note('http-request', f'{self.client_address[0]} {url.path}?{url.query[:40]} ua={(self.headers.get("User-Agent") or "-")[:30]}')
				except Exception:   # noqa: BLE001 - a log never fails a request
					pass
			if url.path == '/health':
				return self._send(200, b'ok')
			if url.path not in ('/screenshot', '/graphs', '/state'):
				return self._send(404, b'try /screenshot, /graphs or /state')
			query = parse_qs(url.query)
			selector = query.pop('window', [None])[0]
			if selector is not None:
				target = windowNumber(selector, [str(i) for i in ids])
				if target is None:
					return self._send(404, f'no window {selector!r}; the workspace has {", ".join(map(str, ids)) or "one"}'.encode())
				if target != index:
					try:
						with urlopen(f'http://127.0.0.1:{base + target}/screenshot?{urlencode(query, doseq=True)}', timeout=25) as reply:
							return self._send(200, reply.read(), 'image/png')
					except (URLError, OSError) as e:
						return self._send(502, f'window {selector} did not answer on port {base + target}: {e}'.encode())
			if url.path in ('/graphs', '/state'):
				future: Future = Future()
				grabber.requested.emit((future, url.path[1:], 1.0))
				try:
					return self._send(200, future.result(timeout=20), 'application/json')
				except NotReady as e:
					return self._send(503, f'not ready: {e}'.encode())
				except Exception as e:  # noqa: BLE001
					return self._send(500, f'{type(e).__name__}: {e}'.encode())
			mode = query.get('mode', ['scene'])[0]
			try:
				scale = min(4.0, max(0.1, float(query.get('scale', ['1'])[0])))
			except ValueError:
				return self._send(400, b'scale must be a number')
			if mode not in ('scene', 'window'):
				return self._send(400, b'mode is scene or window')
			future: Future = Future()
			grabber.requested.emit((future, mode, scale))
			try:
				self._send(200, finish(*future.result(timeout=20)), 'image/png')
			except NotReady as e:
				self._send(503, f'not ready: {e}'.encode())
			except Exception as e:  # noqa: BLE001
				self._send(500, f'{type(e).__name__}: {e}'.encode())

	server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
	server.grabber = grabber  # keep the QObject alive as long as the server
	Thread(target=server.serve_forever, name='screenshot', daemon=True).start()
	return server
