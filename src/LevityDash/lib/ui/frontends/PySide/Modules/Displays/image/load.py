"""Fetching, caching and decoding the pictures of an `image` item. Qt decoding runs on the worker thread.

- URLs are http(s) only, kept on disk under the weather map's cache directory (`<cache>/images/`,
  with `ETag` / `Last-Modified` checked on every refresh), and the cache key is a hash of the URL:
  never the URL itself, which may carry a camera token.
- Local files are paths. Both are capped at `MAX_BYTES`; raster pictures at `MAX_PIXELS`.
- Raster pictures are decoded once, EXIF-rotated and converted to sRGB, then fitted into the item's
  box at device resolution. SVG is drawn through `QSvgRenderer` at that same resolution, so it
  scales crisp.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence
from urllib.parse import urlsplit, unquote

import numpy as np
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
from PySide6.QtGui import QColorSpace, QImage, QImageReader, QPainter
from PySide6.QtSvg import QSvgRenderer

from LevityDash.lib.log import LevityPluginLog
from .fit import (
	displaySource, fitGeometry, isRemote, parseAlign, parseFit, parseFocus, parseTint, remap,
)

__all__ = [
	'MAX_BYTES', 'MAX_PIXELS', 'TIMEOUT', 'LoadError', 'Fetched', 'Rendered', 'cacheDirectory',
	'fetchRemote', 'readLocal', 'resolve', 'renderBody', 'loadRendered',
]

log = LevityPluginLog.getChild('Image')

MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 32_000_000
TIMEOUT = 20.0
USER_AGENT = 'LevityDash (image item; https://github.com/noblecloud/LevityDash)'


class LoadError(Exception):
	"""A source that could not be turned into a picture.

	`kind`: `refused` (not http(s) or a local file), `not-found` (no such file or key value),
	`fetch` (network or HTTP failure), `too-big` (over the byte cap), `too-many-pixels` (over the
	pixel cap), `unsupported` (not an image this build can read) or `decode` (bytes are not a picture).
	`display` is the path to show (never a URL's query or credentials).
	"""

	def __init__(self, kind: str, display: str = '', detail: str = ''):
		self.kind = kind
		self.display = display
		self.detail = detail
		super().__init__(detail or kind)

	@property
	def tile(self) -> bool:
		"""True for a picture that exists but cannot be shown (the error tile); a fetch failure keeps the placeholder."""
		return self.kind in ('too-big', 'too-many-pixels', 'unsupported', 'decode')


@dataclass
class Fetched:
	body: bytes
	etag: Optional[str] = None
	last_modified: Optional[str] = None
	not_modified: bool = False
	from_cache: bool = False
	failed: bool = False
	saved_at: Optional[float] = None


@dataclass
class Rendered:
	image: Optional[QImage] = None
	source_size: tuple[int, int] = (0, 0)
	body: Optional[bytes] = None
	format: str = ''
	not_modified: bool = False
	stale: bool = False
	failed: bool = False
	saved_at: Optional[float] = None
	stamp: Optional[tuple] = None
	etag: Optional[str] = None
	last_modified: Optional[str] = None


def cacheDirectory() -> Path:
	"""`LEVITY_IMAGE_CACHE` if set, else `<weather map cache>/images/` (same root and override)."""
	if override := os.environ.get('LEVITY_IMAGE_CACHE'):
		return Path(override)
	try:
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.data import cacheDirectory as mapCache
		return mapCache() / 'images'
	except Exception:  # noqa: BLE001 - no app paths yet (a bare unit test)
		from LevityDash import LevityDashboard
		return Path(LevityDashboard.paths.user_cache_dir) / 'images'


def _cachePaths(url: str, directory: Path) -> tuple[Path, Path]:
	digest = hashlib.sha1(url.encode('utf-8')).hexdigest()
	return directory / f'{digest}.bin', directory / f'{digest}.json'


def _readMeta(path: Path) -> dict:
	try:
		data = json.loads(path.read_text(encoding='utf-8'))
	except Exception:  # noqa: BLE001 - a corrupt sidecar only costs a fresh request
		return {}
	return data if isinstance(data, dict) else {}


def _writeMeta(path: Path, meta: dict) -> None:
	try:
		path.parent.mkdir(parents=True, exist_ok=True)
		tmp = path.with_suffix('.json.tmp')
		tmp.write_text(json.dumps(meta), encoding='utf-8')
		tmp.replace(path)
	except OSError:
		pass  # a full or read-only disk only costs the next request


def fetchRemote(url: str, cache_dir: Optional[Path] = None, max_bytes: int = MAX_BYTES,
                timeout: float = TIMEOUT, now: Optional[float] = None) -> Fetched:
	"""GET `url` with `If-None-Match` / `If-Modified-Since` when the disk cache has a copy.

	A 304 returns the cached body with `not_modified`; a failed request falls back to the cached body
	(marked `failed`), or raises `LoadError('fetch')` when there is none. An oversized answer raises
	`LoadError('too-big')` without reading past the cap.
	"""
	url = str(url).strip()
	display = displaySource(url)
	if not isRemote(url):
		raise LoadError('refused', display, 'only http(s) URLs and local files are read')
	now = time.time() if now is None else now
	directory = Path(cache_dir) if cache_dir is not None else cacheDirectory()
	body_path, meta_path = _cachePaths(url, directory)
	meta = _readMeta(meta_path)
	try:
		cached = body_path.read_bytes() if body_path.is_file() else None
	except OSError:
		cached = None
	lost_cache = cached is None
	if lost_cache:
		meta = {}
	headers = {'User-Agent': USER_AGENT, 'Accept': 'image/*,*/*;q=0.5'}
	if cached is not None:
		if meta.get('etag'):
			headers['If-None-Match'] = str(meta['etag'])
		if meta.get('last_modified'):
			headers['If-Modified-Since'] = str(meta['last_modified'])
	request = urllib.request.Request(url, headers=headers)

	def fallback(reason: str) -> Fetched:
		if cached is not None:
			return Fetched(cached, meta.get('etag'), meta.get('last_modified'), from_cache=True, failed=True,
			               saved_at=meta.get('saved_at'))
		raise LoadError('fetch', display, reason)

	try:
		with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - scheme checked above
			status = getattr(response, 'status', None) or 200
			if status == 304:
				if cached is not None:
					meta['saved_at'] = now
					_writeMeta(meta_path, meta)
					return Fetched(cached, meta.get('etag'), meta.get('last_modified'), not_modified=True, saved_at=now)
				return fallback('HTTP 304 without a cached copy')
			length = response.headers.get('Content-Length')
			if length is not None:
				try:
					if int(length) > max_bytes:
						raise LoadError('too-big', display, f'{int(length)} bytes')
				except ValueError:
					pass
			body = response.read(max_bytes + 1)
			if len(body) > max_bytes:
				raise LoadError('too-big', display, f'more than {max_bytes} bytes')
			etag = response.headers.get('ETag')
			modified = response.headers.get('Last-Modified')
			try:
				directory.mkdir(parents=True, exist_ok=True)
				tmp = body_path.with_suffix('.bin.tmp')
				tmp.write_bytes(body)
				tmp.replace(body_path)
			except OSError:
				pass
			new_meta = {'etag': etag, 'last_modified': modified, 'saved_at': now}
			_writeMeta(meta_path, new_meta)
			return Fetched(body, etag, modified, saved_at=now)
	except LoadError:
		raise
	except urllib.error.HTTPError as error:
		if error.code == 304 and cached is not None:
			meta['saved_at'] = now
			_writeMeta(meta_path, meta)
			return Fetched(cached, meta.get('etag'), meta.get('last_modified'), not_modified=True, saved_at=now)
		return fallback(f'HTTP {error.code}')
	except Exception as error:  # noqa: BLE001 - URLError, timeout, connection reset
		return fallback(type(error).__name__)


def readLocal(path: Path, max_bytes: int = MAX_BYTES) -> tuple[bytes, tuple]:
	"""(body, (mtime_ns, size)) of a local file, under the byte cap. Raises `LoadError`."""
	path = Path(path).expanduser()
	display = str(path)
	try:
		stat = path.stat()
	except OSError:
		raise LoadError('not-found', display, 'no such file') from None
	if not path.is_file():
		raise LoadError('not-found', display, 'not a file')
	if stat.st_size > max_bytes:
		raise LoadError('too-big', display, f'{stat.st_size} bytes')
	try:
		body = path.read_bytes()
	except OSError:
		raise LoadError('not-found', display, 'could not be read') from None
	return body, (stat.st_mtime_ns, stat.st_size)


def resolve(source: str, folders: Sequence[Path] = ()) -> tuple[str, object]:
	"""`('remote', url)` or `('local', Path)`. A relative path is looked for in `folders`, in order."""
	text = str(source).strip()
	if not text:
		raise LoadError('refused', '', 'empty source')
	if isRemote(text):
		return 'remote', text
	lower = text.lower()
	if lower.startswith('file://'):
		try:
			parts = urlsplit(text)
		except ValueError:
			raise LoadError('refused', displaySource(text), 'bad file URL') from None
		if parts.netloc not in ('', 'localhost'):
			raise LoadError('refused', displaySource(text), 'a file URL names this computer only')
		path = Path(unquote(parts.path))
		return 'local', path
	if lower.startswith(('data:', 'ftp:', 'ftps:', 'mailto:', 'view-source:')):
		raise LoadError('refused', displaySource(text), 'only http(s) URLs and local files are read')
	path = Path(text).expanduser()
	if path.is_absolute():
		return 'local', path
	for folder in folders:
		if folder is None:
			continue
		candidate = Path(folder) / path
		if candidate.is_file():
			return 'local', candidate
	raise LoadError('not-found', text, 'not found next to the board or in a pack folder')


def _isSvg(body: bytes) -> bool:
	head = body.lstrip(b'\xef\xbb\xbf \t\r\n')[:2048].lower()
	return head.startswith(b'<svg') or (head.startswith(b'<?xml') and b'<svg' in head) or b'<svg' in head[:1024] and b'<html' not in head


def _imageArray(image: QImage) -> np.ndarray:
	image = image.convertToFormat(QImage.Format.Format_RGBA8888)
	w, h, stride = image.width(), image.height(), image.bytesPerLine()
	raw = np.frombuffer(image.constBits(), dtype=np.uint8, count=stride*h).reshape(h, stride)
	return raw[:, :w*4].reshape(h, w, 4).copy()


def _arrayImage(pixels: np.ndarray) -> QImage:
	pixels = np.ascontiguousarray(pixels, dtype=np.uint8)
	h, w = pixels.shape[:2]
	return QImage(pixels.data, w, h, w*4, QImage.Format.Format_RGBA8888).copy()


def _tint(image: QImage, tint: str, stops) -> QImage:
	if tint == 'none' or not stops:
		return image
	return _arrayImage(remap(_imageArray(image), stops))


def _svgSize(renderer: QSvgRenderer) -> tuple[float, float]:
	size = renderer.defaultSize()
	w, h = float(size.width()), float(size.height())
	if (w <= 0 or h <= 0) and hasattr(renderer, 'viewBoxF'):
		try:
			box = renderer.viewBoxF()
			w, h = float(box.width()), float(box.height())
		except Exception:  # noqa: BLE001
			pass
	return w, h


def _svgSource(body: bytes, renderer: QSvgRenderer, geometry, output: QImage, painter: QPainter) -> None:
	"""Draw the SVG's `geometry.source` crop into `geometry.dest` at the output's resolution."""
	sw, sh = _svgSize(renderer)
	sx, sy, crop_w, crop_h = geometry.source
	dx, dy, dw, dh = geometry.dest
	if sw <= 0 or sh <= 0:
		return
	kx = dw/(crop_w*sw) if crop_w > 0 else 0.0
	ky = dh/(crop_h*sh) if crop_h > 0 else 0.0
	if kx <= 0 or ky <= 0:
		return
	painter.save()
	painter.setClipRect(QRectF(output.rect()))
	painter.translate(dx - sx*sw*kx, dy - sy*sh*ky)
	painter.scale(kx, ky)
	renderer.render(painter, QRectF(0, 0, sw, sh))
	painter.restore()


def renderBody(body: bytes, *, box: tuple[float, float], fit: str = 'cover', align: str = 'center',
               focus=None, tint: str = 'none', tint_stops=None, display: str = '',
               max_pixels: int = MAX_PIXELS, max_bytes: int = MAX_BYTES) -> Rendered:
	"""Decode `body` and fit it into a `box` of device pixels as a transparent QImage of that size."""
	if len(body) > max_bytes:
		raise LoadError('too-big', display, f'{len(body)} bytes')
	fit = parseFit(fit)
	align = parseAlign(align)
	tint = parseTint(tint)
	if focus is not None:
		focus = parseFocus(focus)
	tw, th = max(1, int(round(box[0]))), max(1, int(round(box[1])))
	output = QImage(tw, th, QImage.Format.Format_ARGB32_Premultiplied)
	output.fill(Qt.GlobalColor.transparent)
	painter = QPainter(output)
	painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
	try:
		if _isSvg(body):
			svgData = QByteArray(body)
			renderer = QSvgRenderer(svgData)
			if not renderer.isValid():
				raise LoadError('decode', display, 'not a valid SVG')
			sw, sh = _svgSize(renderer)
			if sw <= 0 or sh <= 0:
				raise LoadError('decode', display, 'SVG has no size')
			geometry = fitGeometry(sw, sh, tw, th, fit, align, focus)
			_svgSource(body, renderer, geometry, output, painter)
			format = 'svg'
		else:
			data = QByteArray(body)
			buffer = QBuffer(data)
			buffer.open(QIODevice.OpenModeFlag.ReadOnly)
			reader = QImageReader(buffer)
			reader.setAutoTransform(True)
			reader.setDecideFormatFromContent(True)
			size = reader.size()
			if size.isValid() and size.width() > 0 and size.height() > 0:
				count = size.width()*size.height()
				if count > max_pixels:
					raise LoadError('too-many-pixels', display, f'{size.width()}x{size.height()} ({count} pixels)')
			image = reader.read()
			if image.isNull():
				raise LoadError('decode', display, reader.errorString() or 'not an image')
			count = image.width()*image.height()
			if count > max_pixels:
				raise LoadError('too-many-pixels', display, f'{image.width()}x{image.height()} ({count} pixels)')
			space = image.colorSpace()
			if space.isValid():
				converted = image.convertToColorSpace(QColorSpace(QColorSpace.NamedColorSpace.SRgb))
				if converted is not None and not converted.isNull():
					image = converted
			image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
			sw, sh = image.width(), image.height()
			geometry = fitGeometry(sw, sh, tw, th, fit, align, focus)
			sx, sy, crop_w, crop_h = geometry.source
			dx, dy, dw, dh = geometry.dest
			painter.drawImage(
				QRectF(dx, dy, dw, dh), image,
				QRectF(sx*sw, sy*sh, crop_w*sw, crop_h*sh),
			)
			format = 'raster'
	finally:
		painter.end()
	if tint != 'none' and tint_stops:
		output = _tint(output, tint, tint_stops)
	return Rendered(image=output, source_size=(int(round(sw)), int(round(sh))), body=bytes(body), format=format)


def loadRendered(source: str, folders: Sequence[Path] = (), *, cache_dir: Optional[Path] = None,
                 box: tuple[float, float], fit: str = 'cover', align: str = 'center', focus=None,
                 tint: str = 'none', tint_stops=None, have_image: bool = False,
                 previous_stamp: Optional[tuple] = None, max_bytes: int = MAX_BYTES,
                 max_pixels: int = MAX_PIXELS, timeout: float = TIMEOUT) -> Rendered:
	"""Fetch (unless the cache says nothing changed) and render one source. Raises `LoadError`."""
	display = displaySource(source)
	kind, location = resolve(source, folders)
	if kind == 'remote':
		fetched = fetchRemote(location, cache_dir, max_bytes, timeout)
		if fetched.not_modified:
			if have_image:
				return Rendered(not_modified=True, etag=fetched.etag, last_modified=fetched.last_modified,
				                saved_at=fetched.saved_at)
			# a cached copy after a restart: use it
		elif fetched.failed and have_image:
			return Rendered(not_modified=True, stale=True, failed=True, etag=fetched.etag,
			                last_modified=fetched.last_modified, saved_at=fetched.saved_at)
		rendered = renderBody(fetched.body, box=box, fit=fit, align=align, focus=focus, tint=tint,
		                      tint_stops=tint_stops, display=display, max_pixels=max_pixels, max_bytes=max_bytes)
		rendered.etag, rendered.last_modified = fetched.etag, fetched.last_modified
		rendered.stale = fetched.failed
		rendered.failed = fetched.failed
		rendered.saved_at = fetched.saved_at
		return rendered
	path = Path(location)
	body, stamp = readLocal(path, max_bytes)
	display = str(path)
	if have_image and previous_stamp is not None and stamp == previous_stamp:
		return Rendered(not_modified=True, stamp=stamp)
	rendered = renderBody(body, box=box, fit=fit, align=align, focus=focus, tint=tint,
	                      tint_stops=tint_stops, display=display, max_pixels=max_pixels, max_bytes=max_bytes)
	rendered.stamp = stamp
	rendered.saved_at = time.time()
	return rendered
