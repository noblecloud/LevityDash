"""`QGraphicsEffect`s for the Canvas Painter tier, done on the CPU and kept as pictures.

Canvas Painter has no per-item effect. An item with an effect (a drop shadow behind text, a blur, the moon's glow, the
graph's progressive blur) is painted here with a real `QPainter` into a device-resolution `QImage` (the item and its
children, as a `QGraphicsEffect` source would be), the effect is applied to that picture, and the shim draws the result
in place of the item's subtree. The picture is kept in `EffectCache` and thrown away when a `scene.changed` region
touches it or the view's scale moves, so a still frame costs one `drawImage`.

Qt's own effect code does the blurring: `QGraphicsDropShadowEffect` and `QGraphicsBlurEffect` run on a scratch scene
holding the source picture; `ProgressiveBlurEffect` uses the GPU blur (`blurgpu`, on by default on this tier unless
`LEVITY_BLUR_GPU=0`) with its own `blend` as the fallback.
"""
import logging
import os
import time
from math import sqrt

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QPixmap, QTransform
from PySide6.QtWidgets import (
	QGraphicsBlurEffect, QGraphicsDropShadowEffect, QGraphicsItem, QGraphicsOpacityEffect, QGraphicsPixmapItem, QGraphicsScene,
	QStyleOptionGraphicsItem,
)
from shiboken6 import getCppPointer

log = logging.getLogger(__name__)

__all__ = ['EffectCache', 'EffectPicture']

#: Most pixels of one effect picture (a full-HD frame is 2 M). Bigger items keep the shim's old approximation.
MAX_PIXELS = 6_000_000
#: Pictures kept at once.
MAX_ENTRIES = 256

_CLIPS_CHILDREN = QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape
_CLIPS_SELF = QGraphicsItem.GraphicsItemFlag.ItemClipsToShape
_BEHIND = QGraphicsItem.GraphicsItemFlag.ItemStacksBehindParent
_NO_CONTENTS = QGraphicsItem.GraphicsItemFlag.ItemHasNoContents


_WHY = bool(os.environ.get('LEVITY_CANVAS_WHY'))


class EffectPicture:
	"""The picture an effect made: `image` (device pixels, premultiplied) with its top left at `origin` on the device,
	and `area` (scene units) that, when touched by a change, makes it stale."""
	__slots__ = ('image', 'origin', 'area', 'source', 'sourceOrigin', 'stale', 'reused', 'key', 'setting', 'owner', 'leaf', 'state', 'content')

	def __init__(self, image: QImage, origin: QPoint, area: QRectF, source: QImage = None, sourceOrigin: QPoint = None):
		#: The picture of the item itself that the effect was made from: after a change the item is painted again
		#: and, when it came out the same, the effect (the costly part) is not run again.
		self.source = source
		self.sourceOrigin = sourceOrigin
		self.stale = False
		self.reused = False
		#: View transform and placed setting a progressive blur was built for (so a changed ramp or scale is not reused).
		self.key = None
		self.setting = None
		#: C++ pointer of the item whose clip/effect this is, and whether it has no children (then only its own update can
		#: change it; a changed region merely intersecting its area, from a sibling, must not rebuild it).
		self.owner = None
		self.leaf = False
		self.state = None
		#: Scene rectangle whose contents are in the source picture (the item's own box, without the spill room): a changed
		#: region outside it (a sibling card over the margin) cannot change this picture.
		self.content = area
		self.image = image
		self.origin = origin
		self.area = area


def _key(item, base: QTransform):
	return (getCppPointer(item)[0], round(base.m11(), 4), round(base.m22(), 4), round(base.dx(), 2), round(base.dy(), 2))


def _scale(transform: QTransform) -> float:
	return sqrt(abs(transform.determinant())) or 1.0


class EffectCache:
	"""Effect pictures by (item, view transform). `None` is remembered too: an item the effect code cannot do."""

	def __init__(self):
		self._pictures = {}
		self.built = 0
		self.seconds = 0.0
		self.sourceSeconds = 0.0
		self.hits = 0
		#: Pictures marked stale by `invalidate` since the start (cheap, always counted; `why` names them only with `LEVITY_CANVAS_WHY`).
		self.stale = 0
		#: Seconds and builds per item kind (`Class[name]` and the effect's class), for the frame log's `effects_top`.
		self.byKind = {}
		#: `LEVITY_CANVAS_WHY`: stale counts by picture area and kind of change, and the scene's area (set by the layer).
		self.why = {}
		self.sceneArea = 0.0
		#: C++ pointers of leaf items whose `update()` ran since their picture was checked.
		self._updated = set()

	def _hookLeaf(self, item, owner):
		"""Mark `owner` updated when the leaf item calls `update()`: the only signal its own painting can change."""
		hooks = getattr(item, '_levityCanvasEffectHooks', None)
		if hooks is None:
			hooks = []
			try:
				original = item.update

				def update(*args, **kwargs):
					for cache, who in hooks:
						cache._updated.add(who)
					return original(*args, **kwargs)

				item.update = update
				item._levityCanvasEffectHooks = hooks
			except Exception:  # noqa: BLE001 - a C++-only item cannot be hooked; state changes still invalidate it
				return
		if all(entry[0] is not self for entry in hooks):
			hooks.append((self, owner))

	def _leafState(self, item, base: QTransform):
		return (
			item.boundingRect(), item.sceneTransform(), round(item.effectiveOpacity(), 3), item.isVisible(), len(item.childItems()),
			round(base.m11(), 4), round(base.m22(), 4), round(base.dx(), 2), round(base.dy(), 2),
		)

	def _note(self, item, effect, seconds):
		name = getattr(item, 'name', None)
		name = name() if callable(name) else name
		kind = f'{type(item).__name__}[{name or ""}]/{type(effect).__name__ if effect is not None else "clip"}'
		entry = self.byKind.setdefault(kind, [0, 0.0])
		entry[0] += 1
		entry[1] += seconds

	def _content(self, item, effect, pic):
		"""Scene rect whose changes can alter the source picture: the item's own box (not the spill room around it)."""
		try:
			if effect is None:
				return item.mapRectToScene(_clipSourceRect(item))
			if _isProgressive(effect):
				return item.mapRectToScene(item.rect())
			return item.mapRectToScene(_sourceRect(item, effect))
		except Exception:  # noqa: BLE001 - an item that cannot answer is invalidated by the whole area
			return pic.area

	def clear(self):
		self._pictures.clear()

	def __len__(self):
		return len(self._pictures)

	def invalidate(self, regions):
		"""Drop the pictures whose area a changed scene region touches.

		A leaf item's picture (an item with no children, e.g. a glass Border clip) is not dropped for a region touching
		its area: a sibling changing inside that area cannot change it. Its own `update()` or a changed geometry/state
		drops it in `clipPicture` instead.
		"""
		if not self._pictures:
			return
		for pic in self._pictures.values():
			if pic is None or pic.stale:
				continue
			if pic.leaf:
				continue
			content = pic.content
			if any(pic.area.intersects(r) and content.intersects(r) for r in regions):
				pic.stale = True
				self.stale += 1
				if _WHY:  # `LEVITY_CANVAS_WHY=1`: count (cheaply, no logging) which regions made which picture stale
					hit = [r for r in regions if pic.area.intersects(r) and content.intersects(r)]
					whole = any(r.width() * r.height() >= 0.9 * self.sceneArea for r in hit) if self.sceneArea else False
					key = f'{pic.area.toRect().getRect()} {"whole scene" if whole else "region"}'
					self.why[key] = self.why.get(key, 0) + 1

	def supports(self, effect) -> bool:
		return isinstance(effect, (QGraphicsDropShadowEffect, QGraphicsBlurEffect, QGraphicsOpacityEffect)) or _isProgressive(effect)

	def picture(self, item, effect, base: QTransform):
		"""The effect picture of `item` for the view transform `base` (scene to device), or None."""
		key = _key(item, base)
		held = self._pictures.get(key)
		if key in self._pictures and (held is None or not held.stale):
			self.hits += 1
			return held
		t0 = time.perf_counter()
		try:
			pic = _build(item, effect, base, held)
		except Exception:  # noqa: BLE001 - a broken effect must not take the frame down
			log.exception('Canvas effect picture failed')
			pic = None
		self.seconds += time.perf_counter() - t0
		self._note(item, effect, time.perf_counter() - t0)
		if pic is not None and not pic.reused:
			pic.content = self._content(item, effect, pic)
		if len(self._pictures) >= MAX_ENTRIES:
			self._pictures.clear()
		self._pictures[key] = pic
		self.built += pic is not None and not pic.reused
		return pic


	def clipPicture(self, item, base: QTransform):
		"""The picture of `item` and its subtree painted with a real `QPainter`, which clips to a shape exactly (Canvas
		Painter clips to rectangles only), for the view transform `base`; or None."""
		key = ('clip',) + _key(item, base)
		owner = key[1]
		held = self._pictures.get(key)
		if held is not None and held.leaf:
			if owner in self._updated:
				self._updated.discard(owner)
				held.stale = True
			elif not held.stale:
				try:
					if held.state != self._leafState(item, base):
						held.stale = True
				except RuntimeError:
					held.stale = True
		if key in self._pictures and (held is None or not held.stale):
			self.hits += 1
			return held
		t0 = time.perf_counter()
		try:
			pic = _buildClip(item, base)
		except Exception:  # noqa: BLE001
			log.exception('Canvas clip picture failed')
			pic = None
		self.seconds += time.perf_counter() - t0
		self._note(item, None, time.perf_counter() - t0)
		if pic is not None:
			pic.owner = owner
			pic.content = self._content(item, None, pic)
			try:
				pic.leaf = not item.childItems()
			except RuntimeError:
				pic.leaf = False
			if pic.leaf:
				try:
					pic.state = self._leafState(item, base)
				except RuntimeError:
					pic.leaf = False
				else:
					self._hookLeaf(item, owner)
			self._updated.discard(owner)
		if len(self._pictures) >= MAX_ENTRIES:
			self._pictures.clear()
		self._pictures[key] = pic
		self.built += 1
		return pic


def isRectPath(path) -> bool:
	"""True when `path` is one plain rectangle (what `addRect` makes): the only clip Canvas Painter can do."""
	n = path.elementCount()
	if n == 0:
		return True
	if n > 6:
		return False
	for i in range(n):
		if path.elementAt(i).type == path.ElementType.CurveToElement:
			return False
	return True


def hasCurves(path) -> bool:
	"""True when `path` has a curve: a rounded or elliptical shape. (A stroked rectangle's outline is a polygon and counts as a rectangle.)"""
	return any(path.elementAt(i).type == path.ElementType.CurveToElement for i in range(path.elementCount()))


_CLIPS_ANY = (_CLIPS_CHILDREN | _CLIPS_SELF).value


def clipsToCurve(item) -> bool:
	"""True when `item` clips itself or its children to a shape with curves."""
	# the flag test on plain ints: Qt's flag enums cost ~3 us per `&` or `|` in Python, and this runs for every item of every repaint
	return bool(item.flags().value & _CLIPS_ANY) and hasCurves(item.shape())


def _isProgressive(effect) -> bool:
	return type(effect).__name__ == 'ProgressiveBlurEffect'


# Section: the source picture

def _sourceRect(item, effect) -> QRectF:
	"""The item and its children, in the item's coordinates."""
	if _isProgressive(effect):  # a graph's scrolling proxy is far wider than the graph: only its rect (and the spill) counts
		m = effect._margin()
		return item.rect().adjusted(-m, -m, m, m)
	return item.boundingRect().united(item.childrenBoundingRect())


def _paintTree(p: QPainter, item, toImage: QTransform, rootOpacity: float, cache: 'EffectCache', option, top: bool = True):
	"""Paint `item` and its descendants into `p`, `toImage` taking scene to picture pixels."""
	if not item.isVisible():
		return
	own = item.effectiveOpacity()
	if own <= 0:
		return
	effect = None if top else item.graphicsEffect()
	if effect is not None and (not effect.isEnabled() or not cache.supports(effect)):
		effect = None
	p.save()
	try:
		p.setTransform(item.sceneTransform() * toImage)
		if item.flags() & _CLIPS_SELF:
			p.setClipPath(item.shape(), Qt.ClipOperation.IntersectClip)
		if effect is not None:
			# A nested effect: its picture replaces the subtree. Local to this picture, so not cached across frames.
			pic = _build(item, effect, toImage)
			if pic is not None:
				p.setTransform(QTransform())
				p.setOpacity(own / (rootOpacity or 1.0))
				p.drawImage(pic.origin, pic.image)
				return
		p.setOpacity(own / (rootOpacity or 1.0))
		if not item.flags() & _NO_CONTENTS:
			option.rect = item.boundingRect().toRect()
			option.exposedRect = item.boundingRect()
			try:
				item.paint(p, option, None)
			except Exception:  # noqa: BLE001
				log.debug('paint failed inside an effect source', exc_info=True)
		children = item.childItems()
		behind = [c for c in children if c.flags() & _BEHIND]
		front = [c for c in children if not c.flags() & _BEHIND]
		for c in behind:
			_paintTree(p, c, toImage, rootOpacity, cache, option, False)
		if item.flags() & _CLIPS_CHILDREN:
			p.setClipPath(item.shape(), Qt.ClipOperation.IntersectClip)
		for c in front:
			_paintTree(p, c, toImage, rootOpacity, cache, option, False)
	finally:
		p.restore()


def _sourceImage(item, effect, base: QTransform, rect: QRectF):
	"""(image, device origin) of the item's subtree over `rect` (item coordinates), at the device resolution."""
	toDevice = item.sceneTransform() * base
	box = toDevice.mapRect(rect).toAlignedRect()
	if box.isEmpty() or box.width() * box.height() > MAX_PIXELS:
		return None, None
	image = QImage(box.size(), QImage.Format.Format_ARGB32_Premultiplied)
	image.fill(Qt.GlobalColor.transparent)
	p = QPainter(image)
	p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing | QPainter.RenderHint.SmoothPixmapTransform)
	toImage = base * QTransform.fromTranslate(-box.x(), -box.y())
	option = QStyleOptionGraphicsItem()
	# The root's own opacity is applied when the picture is drawn, so inside it counts as 1.
	_paintTree(p, item, toImage, item.effectiveOpacity(), _nestedCache, option, True)
	p.end()
	return image, box.topLeft()


#: Nested effects (an effect inside an effect's source) are built on the spot; this cache only carries the type checks.
_nestedCache = EffectCache()


# Section: applying an effect

def _scratchRender(source: QImage, make, offset: QPoint):
	"""`source` run through the Qt effect `make()` returns, on a scratch scene (Qt's own blur, exactly)."""
	scene = QGraphicsScene()
	item = QGraphicsPixmapItem(QPixmap.fromImage(source))
	effect = make()
	item.setGraphicsEffect(effect)
	scene.addItem(item)
	rect = effect.boundingRectFor(QRectF(0, 0, source.width(), source.height())).toAlignedRect()
	if rect.width() * rect.height() > MAX_PIXELS * 2:
		return None, None
	scene.setSceneRect(QRectF(rect))
	out = QImage(rect.size(), QImage.Format.Format_ARGB32_Premultiplied)
	out.fill(Qt.GlobalColor.transparent)
	p = QPainter(out)
	p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
	scene.render(p, QRectF(0, 0, rect.width(), rect.height()), QRectF(rect))
	p.end()
	scene.removeItem(item)
	return out, offset + rect.topLeft()


def _progressiveBlur(image: QImage, setting, pad: int) -> QImage:
	"""Progressive blur for the canvas tier: the GPU pass when there is one (on by default on this tier, unless
	`LEVITY_BLUR_GPU=0`), else the CPU blend of `progressiveblur.py`. The QPainter tier keeps its own switch."""
	from LevityDash.lib.ui import progressiveblur
	from LevityDash.lib.ui.frontends.PySide import blurgpu
	try:
		if not blurgpu.enabled():
			blurgpu.enable()
		out = progressiveblur._gpu(image, setting, pad)
	except Exception:  # noqa: BLE001 - a broken GPU path falls back to the reference blend
		log.exception('Progressive blur GPU path failed; using the CPU blend')
		out = None
	return out if out is not None else progressiveblur.blend(image, setting, pad)


def _clipSourceRect(item) -> QRectF:
	"""The rect of `item` (in its own coordinates) that its clip picture paints."""
	if item.flags() & _CLIPS_CHILDREN:  # children show only inside the shape
		return item.boundingRect().united(item.shape().boundingRect())
	return item.boundingRect().united(item.childrenBoundingRect())


def _buildClip(item, base: QTransform):
	rect = _clipSourceRect(item)
	if rect.isEmpty():
		return None
	image, origin = _sourceImage(item, None, base, rect)
	if image is None:
		return None
	return EffectPicture(image, origin, base.inverted()[0].mapRect(QRectF(origin.x(), origin.y(), image.width(), image.height())))


def _build(item, effect, base: QTransform, reuse=None):
	rect = _sourceRect(item, effect)
	if rect.isEmpty():
		return None
	if isinstance(effect, QGraphicsDropShadowEffect) or isinstance(effect, QGraphicsBlurEffect):
		image, origin = _sourceImage(item, effect, base, rect)
		if image is None:
			return None
		if reuse is not None and reuse.sourceOrigin == origin and reuse.source == image:
			reuse.stale = False
			reuse.reused = True
			return reuse
		s = _scale(item.sceneTransform() * base)
		if isinstance(effect, QGraphicsDropShadowEffect):
			blur, off, color = effect.blurRadius() * s, effect.offset() * s, effect.color()

			def make():
				e = QGraphicsDropShadowEffect()
				e.setBlurRadius(blur)
				e.setOffset(off)
				e.setColor(color)
				return e
		else:
			blur, hints = effect.blurRadius() * s, effect.blurHints()

			def make():
				e = QGraphicsBlurEffect()
				e.setBlurRadius(blur)
				e.setBlurHints(hints)
				return e
		out, at = _scratchRender(image, make, origin)
		if out is None:
			return None
		return EffectPicture(out, at, base.inverted()[0].mapRect(QRectF(at.x(), at.y(), out.width(), out.height())), image, origin)
	if isinstance(effect, QGraphicsOpacityEffect):
		image, origin = _sourceImage(item, effect, base, rect)
		if image is None:
			return None
		if reuse is not None and reuse.sourceOrigin == origin and reuse.source == image:
			reuse.stale = False
			reuse.reused = True
			return reuse
		opacity = effect.opacity()
		out = QImage(image.size(), QImage.Format.Format_ARGB32_Premultiplied)
		out.fill(Qt.GlobalColor.transparent)
		p = QPainter(out)
		p.setOpacity(opacity)
		p.drawImage(0, 0, image)
		p.end()
		return EffectPicture(out, origin, base.inverted()[0].mapRect(QRectF(origin.x(), origin.y(), out.width(), out.height())), image, origin)
	if _isProgressive(effect):
		image, origin = _sourceImage(item, effect, base, rect)
		if image is None:
			return None
		setting = effect._placed()
		toDevice = item.sceneTransform() * base
		horizontal = setting.edge in ('left', 'right')
		pad = int(round((toDevice.m11() if horizontal else toDevice.m22()) * effect._margin()))
		key = (_key(item, base), setting)
		# A cleared EffectCache (a full repaint) still finds the last picture on the effect: the source is painted
		# again and compared, and an unchanged strip is not blurred again.
		held = getattr(effect, '_canvasPicture', None)
		for candidate in (reuse, held):
			if candidate is None or candidate.key != key or candidate.sourceOrigin != origin or candidate.source != image:
				continue
			candidate.stale = False
			candidate.reused = True
			return candidate
		out = _progressiveBlur(image, setting, pad)
		picture = EffectPicture(out, origin, base.inverted()[0].mapRect(QRectF(origin.x(), origin.y(), out.width(), out.height())), image, origin)
		picture.key = key
		picture.setting = setting
		effect._canvasPicture = picture
		return picture
	return None
