"""`type: image`: local and URL pictures, fit modes, states, caching, privacy and cross-fades."""
import logging
import struct
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib import valuesource
from LevityDash.lib.ui import density
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.image.fit import (
	displaySource, fitGeometry, isLiteralSource, keyCredit, parseFocus, parseRadius, redactUrl,
)
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.image.item import Image as ImageItem
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.image.load import (
	LoadError, fetchRemote, renderBody, resolve,
)

RED = (220, 40, 30)
BLUE = (30, 70, 220)


# -- generated pictures (no photographs in the repo) -------------------------------------------------

def _image_bytes(color=RED, size=(64, 48), fmt='PNG', gradient=None) -> bytes:
	image = QImage(*size, QImage.Format.Format_RGBA8888)
	if gradient:
		for y in range(size[1]):
			for x in range(size[0]):
				t = (x/(size[0] - 1) if size[0] > 1 else 0)
				r = int(gradient[0][0]*(1 - t) + gradient[1][0]*t)
				g = int(gradient[0][1]*(1 - t) + gradient[1][1]*t)
				b = int(gradient[0][2]*(1 - t) + gradient[1][2]*t)
				image.setPixelColor(x, y, QColor(r, g, b))
	else:
		image.fill(QColor(*color, 255))
	data = QByteArray()
	buffer = QBuffer(data)
	buffer.open(QIODevice.OpenModeFlag.WriteOnly)
	assert image.save(buffer, fmt)
	buffer.close()
	return bytes(data)


def _svg_bytes(color='#dc281e', size=(200, 100)) -> bytes:
	w, h = size
	return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}"><rect width="{w}" height="{h}" fill="{color}"/></svg>'.encode()


def _chunk(tag: bytes, data: bytes) -> bytes:
	return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data) & 0xffffffff)


def _oversized_png(w=8000, h=5000) -> bytes:
	header = _chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
	row = b'\x00' + b'\x00'*(w*3)
	return b'\x89PNG\r\n\x1a\n' + header + _chunk(b'IDAT', zlib.compress(row, 1)) + _chunk(b'IEND', b'')


# -- helpers ------------------------------------------------------------------------------------------

class _Source:
	def __init__(self, value=None):
		self.value = value
		self.callbacks = []
		self.released = False

	def get(self):
		return self.value

	def subscribe(self, callback):
		self.callbacks.append(callback)

		def unsubscribe():
			if callback in self.callbacks:
				self.callbacks.remove(callback)
		return unsubscribe

	def set(self, value):
		self.value = value
		for callback in list(self.callbacks):
			callback(value)

	def release(self):
		self.released = True
		self.callbacks.clear()


def _stand_in(sources):
	def opener(text, label='', effect=''):
		return sources.get(text)
	return opener


def _image(dashboard, **settings):
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '50%', 'height': '40%'})
	sandbox.state = {'items': [{
		'type': 'image', 'name': 'picture',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		**settings,
	}]}
	dashboard.app.processEvents()
	return sandbox, next(c for c in sandbox.childPanels if isinstance(c, ImageItem))


def _grab(item, background=(255, 255, 255, 255)) -> QImage:
	rect = item.rect()
	image = QImage(max(1, int(rect.width())), max(1, int(rect.height())), QImage.Format.Format_ARGB32)
	image.fill(QColor(*background))
	painter = QPainter(image)
	item.paint(painter, None, None)
	painter.end()
	return image


def _centre(image: QImage):
	pixel = image.pixelColor(image.width()//2, image.height()//2)
	return pixel.red(), pixel.green(), pixel.blue()


def _wait(dashboard, condition, timeout=5.0, message=''):
	dashboard.wait_until(condition, timeout=timeout, message=message)


def _close(pixel, colour, tolerance=60):
	return all(abs(a - b) <= tolerance for a, b in zip(pixel, colour))


# -- fit arithmetic ------------------------------------------------------------------------------------

def test_cover_crops_a_portrait_in_a_landscape_box_and_keeps_focus_in_frame():
	without = fitGeometry(200, 400, 400, 200, 'cover')
	assert without.dest == (0, 0, 400, 200)
	assert without.source == pytest.approx((0, 0.375, 1, 0.25))
	x, y = without.toBox(0.5, 0.5)
	assert (x, y) == pytest.approx((200, 100))
	with_focus = fitGeometry(200, 400, 400, 200, 'cover', focus=(0.5, 0.2))
	assert with_focus.source == pytest.approx((0, 0.075, 1, 0.25))
	_, mapped = with_focus.toBox(0.5, 0.2)
	assert mapped == pytest.approx(100)  # the focus point sits in the middle of the box


def test_focus_clamps_at_the_picture_edge_and_its_place_follows_align():
	fit = fitGeometry(400, 200, 200, 400, 'cover', align='center', focus=(0.1, 0.5))
	assert fit.source == pytest.approx((0, 0, 0.25, 1))
	at_top = fitGeometry(200, 400, 400, 200, 'cover', align='center', focus=(0.5, 0.4))
	assert at_top.source[1] == pytest.approx(0.4 - 0.25*0.5)
	right = fitGeometry(200, 400, 400, 200, 'cover', align='left', focus=(0.5, 0.5))
	left = fitGeometry(200, 400, 400, 200, 'cover', align='right', focus=(0.5, 0.5))
	assert left.source == pytest.approx((0, 0.375, 1, 0.25))
	assert right.source == pytest.approx((0, 0.375, 1, 0.25))  # no horizontal crop to shift


def test_contain_aligns_the_whole_picture_and_fill_stretches_it():
	contain = fitGeometry(400, 200, 300, 300, 'contain')
	assert contain.dest == pytest.approx((0, 75, 300, 150))
	assert contain.source == (0, 0, 1, 1)
	assert fitGeometry(400, 200, 300, 300, 'contain', align='top').dest == pytest.approx((0, 0, 300, 150))
	assert fitGeometry(400, 200, 300, 300, 'contain', align='bottom').dest == pytest.approx((0, 150, 300, 150))
	fill = fitGeometry(400, 200, 300, 300, 'fill')
	assert fill.dest == (0, 0, 300, 300) and fill.source == (0, 0, 1, 1)


def test_bad_fit_settings_are_refused():
	with pytest.raises(ValueError):
		fitGeometry(10, 10, 10, 10, 'stretch')
	with pytest.raises(ValueError):
		parseFocus([0.2, 1.4])
	with pytest.raises(ValueError):
		parseRadius('-3px')
	assert parseRadius('6%') == '6%' and parseRadius(None) is None
	assert parseFocus([0.25, 0.75]) == (0.25, 0.75)


def test_source_strings_paths_logging_and_credit_keys():
	assert isLiteralSource('https://example.test/art.jpg') and isLiteralSource('plans/room.svg')
	assert isLiteralSource('cover.png') and not isLiteralSource('media.now.art')
	assert redactUrl('https://user:pw@example.test/art.jpg?token=secret#x') == 'https://example.test/art.jpg'
	assert redactUrl('ftp://host.test/art.jpg?token=secret') == 'ftp://host.test/art.jpg'
	assert redactUrl('data:image/png;base64,secret') == 'data:<omitted>'
	assert displaySource('https://example.test/art.jpg?token=secret') == '/art.jpg'
	assert keyCredit('media.now.art') == 'media.now.art.credit'
	assert keyCredit('media.now.art#tv') == 'media.now.art.credit#tv'
	assert keyCredit('a.b + c') is None


def test_a_relative_file_is_found_in_the_first_folder_that_has_it(tmp_path):
	first, second = tmp_path / 'board', tmp_path / 'pack'
	first.mkdir()
	second.mkdir()
	(second / 'art.svg').write_bytes(_svg_bytes())
	assert resolve('art.svg', [first, second]) == ('local', second / 'art.svg')
	(first / 'art.svg').write_bytes(_svg_bytes())
	assert resolve('art.svg', [first, second]) == ('local', first / 'art.svg')
	with pytest.raises(LoadError) as caught:
		resolve('missing.svg', [first, second])
	assert caught.value.kind == 'not-found'


# -- local files --------------------------------------------------------------------------------------

@pytest.mark.parametrize('kind', ['png', 'jpg', 'svg'])
def test_local_png_jpeg_and_svg_draw(dashboard, tmp_path, kind):
	if kind == 'svg':
		path = tmp_path / 'picture.svg'
		path.write_bytes(_svg_bytes('#dc281e'))
		colour = RED
	else:
		path = tmp_path / f'picture.{kind}'
		path.write_bytes(_image_bytes(RED, fmt='JPEG' if kind == 'jpg' else 'PNG'))
		colour = RED
	sandbox, item = _image(dashboard, source=str(path), fit='fill')
	try:
		_wait(dashboard, lambda: item._picture is not None and item._picture.image is not None)
		assert item._sourceSize == ((200, 100) if kind == 'svg' else (64, 48))
		pixel = _centre(_grab(item))
		assert _close(pixel, colour, 45), pixel
		assert item._error is None
	finally:
		sandbox.delete()


def test_a_bad_url_logs_once_without_its_token(dashboard, tmp_path, monkeypatch, caplog):
	monkeypatch.setenv('LEVITY_IMAGE_CACHE', str(tmp_path / 'cache'))
	server = HttpServer(status=404)
	try:
		url = server.url('/camera/snap.jpg?token=supersecret')
		with caplog.at_level(logging.WARNING):
			sandbox, item = _image(dashboard, source=url)
			try:
				_wait(dashboard, lambda: item._failedFor == url)
				item._refreshNow()
				_wait(dashboard, lambda: len(server.requests) >= 2)
				time.sleep(0.1)
				messages = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
			finally:
				sandbox.delete()
		mentions = [m for m in messages if '/camera/snap.jpg' in m or m.startswith('image')]
		assert sum('could not be loaded' in m for m in mentions) == 1, mentions
		assert not any('supersecret' in m for m in messages), messages
		assert not any('token=' in m for m in messages), messages
	finally:
		server.close()


def test_an_undecodable_file_is_an_error_tile_naming_the_path(dashboard, tmp_path, caplog):
	path = tmp_path / 'broken.png'
	path.write_bytes(b'this is not a picture')
	with caplog.at_level(logging.WARNING):
		sandbox, item = _image(dashboard, source=str(path))
		try:
			_wait(dashboard, lambda: item._error is not None)
			assert item._error['kind'] == 'decode'
			assert item._error['path'] == str(path)
			assert item._picture is None
			image = _grab(item)
			# the error tile paints something in the middle rather than leaving it blank
			assert _centre(image) != (255, 255, 255)
		finally:
			sandbox.delete()


def test_an_undecodable_url_error_tile_names_its_path_not_the_token(dashboard, tmp_path, monkeypatch, caplog):
	monkeypatch.setenv('LEVITY_IMAGE_CACHE', str(tmp_path / 'cache'))
	server = HttpServer(body=b'not a picture')
	try:
		url = server.url('/broken/snap.png?token=hiddensecret')
		with caplog.at_level(logging.WARNING):
			sandbox, item = _image(dashboard, source=url)
			try:
				_wait(dashboard, lambda: item._error is not None)
				assert item._error['path'] == '/broken/snap.png'
				assert 'hiddensecret' not in str(item._error)
				messages = [r.getMessage() for r in caplog.records]
				assert not any('hiddensecret' in m for m in messages)
			finally:
				sandbox.delete()
	finally:
		server.close()


def test_a_forty_megapixel_file_is_refused(dashboard, tmp_path):
	path = tmp_path / 'huge.png'
	path.write_bytes(_oversized_png(8000, 5000))
	with pytest.raises(LoadError) as caught:
		renderBody(path.read_bytes(), box=(100, 100))
	assert caught.value.kind == 'too-many-pixels'
	assert caught.value.tile
	sandbox, item = _image(dashboard, source=str(path))
	try:
		_wait(dashboard, lambda: item._error is not None)
		assert item._error['kind'] == 'too-many-pixels'
		assert str(path) in item._error['path']
	finally:
		sandbox.delete()


def test_an_oversized_download_is_refused_by_its_length_or_bytes(dashboard, tmp_path, monkeypatch):
	monkeypatch.setenv('LEVITY_IMAGE_CACHE', str(tmp_path / 'cache'))
	big = _image_bytes(RED, size=(10, 10))
	server = HttpServer(body=big)
	try:
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.image import load
		with pytest.raises(LoadError) as caught:
			fetchRemote(server.url('/big.png'), cache_dir=tmp_path / 'cache', max_bytes=10)
		assert caught.value.kind == 'too-big'
	finally:
		server.close()


# -- URLs, cache, ETag / Last-Modified ----------------------------------------------------------------

@pytest.mark.parametrize('use_etag', [True, False])
def test_a_url_from_a_local_server_draws_and_refreshes_with_a_conditional_request(tmp_path, use_etag):
	body = _image_bytes(RED)
	server = HttpServer(body=body, etag='"art-1"' if use_etag else None,
	                    modified='Wed, 21 Oct 2015 07:28:00 GMT' if not use_etag else None)
	try:
		cache = tmp_path / 'cache'
		url = server.url('/art.png?token=private')
		first = fetchRemote(url, cache_dir=cache)
		assert first.body == body and first.etag == ('"art-1"' if use_etag else None)
		second = fetchRemote(url, cache_dir=cache)
		assert second.not_modified and second.body == body
		assert len(server.requests) == 2
		last = server.requests[-1]
		if use_etag:
			assert last['if_none_match'] == '"art-1"'
		else:
			assert last['if_modified_since'] == 'Wed, 21 Oct 2015 07:28:00 GMT'
		# the cache is keyed by a hash: the URL and its token are not on disk
		for path in cache.iterdir():
			assert 'private' not in path.name
			if path.suffix == '.json':
				assert 'private' not in path.read_text()
	finally:
		server.close()


def test_a_url_picture_draws_in_the_item(dashboard, tmp_path, monkeypatch):
	monkeypatch.setenv('LEVITY_IMAGE_CACHE', str(tmp_path / 'cache'))
	server = HttpServer(body=_image_bytes(RED, size=(64, 64)))
	try:
		sandbox, item = _image(dashboard, source=server.url('/art.png'), fit='fill')
		try:
			_wait(dashboard, lambda: item._picture is not None and item._picture.image is not None)
			assert _close(_centre(_grab(item)), RED, 45)
			assert item._error is None
		finally:
			sandbox.delete()
	finally:
		server.close()


def test_a_url_key_updates_the_picture_and_cross_fades_then_respects_none(dashboard, tmp_path, monkeypatch):
	monkeypatch.setenv('LEVITY_IMAGE_CACHE', str(tmp_path / 'cache'))
	red_path = tmp_path / 'red.png'
	blue_path = tmp_path / 'blue.png'
	red_path.write_bytes(_image_bytes(RED))
	blue_path.write_bytes(_image_bytes(BLUE))
	sources = {'media.now.art': _Source(str(red_path))}
	valuesource.installStandIn(_stand_in(sources))
	sandbox, item = _image(dashboard, source='media.now.art', fit='fill')
	try:
		_wait(dashboard, lambda: item._picture is not None and item._picture.image is not None)
		assert _close(_centre(_grab(item)), RED)
		assert item._fadeFrom is None  # the first picture never animates
		sources['media.now.art'].set(str(blue_path))
		_wait(dashboard, lambda: item._fadeFrom is not None and item._fadeProgress() > 0.15)
		mid = _centre(_grab(item, background=(0, 0, 0, 255)))
		assert mid[0] > 40 and mid[2] > 30 and not _close(mid, RED, 10) and not _close(mid, BLUE, 10), mid
		_wait(dashboard, lambda: item._fadeFrom is None)
		assert _close(_centre(_grab(item)), BLUE)
		# `change-animation: none` swaps at once
		item.changeAnimation = 'none'
		assert item._changeDisabled
		sources['media.now.art'].set(str(red_path))
		_wait(dashboard, lambda: item._picture is not None and item._pictureSource == str(red_path)
		      and _close(_centre(_grab(item)), RED))
		assert item._fadeFrom is None
	finally:
		sandbox.delete()
		valuesource.installStandIn(None)


def test_a_failed_refresh_keeps_the_picture_and_dims_it_after_stale_after(dashboard, tmp_path, monkeypatch):
	monkeypatch.setenv('LEVITY_IMAGE_CACHE', str(tmp_path / 'cache'))
	server = HttpServer(body=_image_bytes(BLUE, size=(64, 64)))
	sandbox = None
	try:
		url = server.url('/art.png')
		sandbox, item = _image(dashboard, source=url, fit='fill', refresh='60ms', **{'stale-after': '120ms'})
		_wait(dashboard, lambda: item._picture is not None and item._picture.image is not None)
		assert not item._stale and item._dimAlpha() == 1.0
		server.status = 500
		_wait(dashboard, lambda: item._hadFailure, timeout=5)
		assert item._picture is not None and not item._stale  # not stale yet
		_wait(dashboard, lambda: item._stale, timeout=5)
		_wait(dashboard, lambda: item._picture is not None and item._dimAlpha() < 1.0)
		noticeable = _centre(_grab(item, background=(0, 0, 0, 255)))
		assert max(noticeable) < 220  # the picture is still there, dimmed
	finally:
		if sandbox is not None:
			sandbox.delete()
		server.close()


def test_mono_and_duotone_tint_map_luminance_to_theme_colours(dashboard, tmp_path):
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.image.fit import remap
	import numpy as np
	pixels = np.array([[[0, 0, 0, 255], [255, 255, 255, 255], [200, 80, 30, 255]]], dtype=np.uint8)
	mapped = remap(pixels, ((0.0, (10, 20, 30)), (0.5, (100, 100, 100)), (1.0, (240, 250, 255))))
	assert tuple(mapped[0, 0, :3]) == (10, 20, 30) and tuple(mapped[0, 1, :3]) == (240, 250, 255)
	assert mapped[0, 0, 3] == 255
	path = tmp_path / 'red.png'
	path.write_bytes(_image_bytes(RED, size=(64, 64)))
	sandbox, item = _image(dashboard, source=str(path), fit='fill', tint='mono')
	try:
		_wait(dashboard, lambda: item._picture is not None and item._picture.image is not None)
		stops = item._tintStops()
		assert 2 <= len(stops) <= 3 and stops[0][0] == 0.0 and stops[-1][0] == 1.0
		mono = _centre(_grab(item))
		assert max(mono) - min(mono) <= 8 and not _close(mono, RED, 20), mono  # grey from the theme's colours
		item.tint = 'duotone'
		_wait(dashboard, lambda: item._renderedKey is not None and item._renderedKey[5] == 'duotone'
		      and item._picture is not None and _centre(_grab(item)) != RED)
		assert len(item._tintStops()) == 2
	finally:
		sandbox.delete()


def test_no_value_shows_the_placeholder_glyph_and_credit_caption_hide_near(dashboard, tmp_path):
	sources = {'media.now.art': _Source(None), 'media.now.art.credit': _Source('Made-up picture')}
	valuesource.installStandIn(_stand_in(sources))
	sandbox, item = _image(dashboard, source='media.now.art', credit=True, caption='A caption')
	try:
		_wait(dashboard, lambda: item._picture is None)
		image = _grab(item, background=(0, 0, 0, 0))
		assert any(image.pixelColor(x, y).alpha() > 0 for x in range(0, image.width(), 4) for y in range(0, image.height(), 4))
		density.reset()
		assert item._showText() is True
		item._densityName = lambda: 'near'
		assert item._showText() is False
	finally:
		sandbox.delete()
		valuesource.installStandIn(None)


def test_credit_text_comes_from_the_key_sibling_and_survives_release(dashboard, tmp_path):
	path = tmp_path / 'art.png'
	path.write_bytes(_image_bytes(RED))
	credit = _Source('Made-up source')
	art = _Source(str(path))
	valuesource.installStandIn(_stand_in({'media.now.art': art, 'media.now.art.credit': credit}))
	sandbox, item = _image(dashboard, source='media.now.art', credit=True)
	try:
		_wait(dashboard, lambda: item._picture is not None and item._creditText == 'Made-up source')
		credit.set('Another source')
		_wait(dashboard, lambda: item._creditText == 'Another source')
	finally:
		sandbox.delete()
		valuesource.installStandIn(None)


# -- a tiny local HTTP server -------------------------------------------------------------------------

class HttpServer:
	def __init__(self, body=b'', status=200, etag=None, modified=None, cache_headers=True):
		self.body = body
		self.status = status
		self.etag = etag
		self.modified = modified
		self.requests = []
		owner = self

		class Handler(BaseHTTPRequestHandler):
			def do_GET(self):
				owner.requests.append({
					'path': self.path,
					'if_none_match': self.headers.get('If-None-Match'),
					'if_modified_since': self.headers.get('If-Modified-Since'),
				})
				if owner.status != 200:
					self.send_response(owner.status)
					self.send_header('Content-Length', '0')
					self.end_headers()
					return
				if (owner.etag and self.headers.get('If-None-Match') == owner.etag) or (
					not owner.etag and owner.modified and self.headers.get('If-Modified-Since') == owner.modified
				):
					self.send_response(304)
					self.send_header('ETag', owner.etag) if owner.etag else self.send_header('Last-Modified', owner.modified)
					self.end_headers()
					return
				body = owner.body
				self.send_response(200)
				self.send_header('Content-Length', str(len(body)))
				if owner.etag:
					self.send_header('ETag', owner.etag)
				if owner.modified:
					self.send_header('Last-Modified', owner.modified)
				self.end_headers()
				self.wfile.write(body)

			def log_message(self, *args):
				pass

		self.server = HTTPServer(('127.0.0.1', 0), Handler)
		self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
		self.thread.start()

	@property
	def port(self):
		return self.server.server_port

	def url(self, path='/art.png'):
		return f'http://127.0.0.1:{self.port}{path}'

	def close(self):
		self.server.shutdown()
		self.server.server_close()
