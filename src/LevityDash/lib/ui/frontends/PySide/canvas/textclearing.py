"""Quieter clouds behind text (`[Sky] cloud-clear-text`, 0..1, off by default).

A label over a sunlit cloud loses against it, whatever its colour: cloud is white in one half of a word and shade in the
other. So the cloud gives way, not the text: near every label of the board the brightest cloud is brought down toward the
sky behind it, with a wide soft edge, more for small text than for the big readings, which carry themselves. Only what is
brighter than the sky is touched (a `Darken` blend with the ground's own colours): deep blue sky stays as it is, so there
is no box to see, and at night, when cloud is as dark as the sky, nothing changes at all. A pale ground (haze, overcast,
sunset, the foot of a day sky) is too bright to be a goal itself: there the goal is the same colour, no lighter than
`GOAL`, and the open sky behind a label dims a little with the cloud.

It is done once on each finished sky picture (one `drawImage` at the cloud resolution), not in any paint. Labels on a card
with a face of its own (glass or a fill) are left out: the card is what they sit on.
"""
from __future__ import annotations

from typing import List, Tuple

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib.ui.readability import LUMA, smoothstep

__all__ = ['textBoxes', 'clearing', 'clearText']

#: The mask is drawn this wide and scaled up: it is all soft edges, equally soft at every picture size.
WIDTH = 144
#: Text up to SMALL of the window's height gets all of the clearing, from BIG on this share of it.
SMALL, BIG, BIG_SHARE = 0.035, 0.11, 0.75
#: What cloud is brought down to: the ground's colour, this much of the way to white.
LIFT = 0.10
#: ... and no lighter than this (luma 0..1): what a mid grey caption still stands out from.
GOAL = 0.27
#: The share of the clearing that a bright closed sky gets all over (`overall`).
CLOSED = 0.5


def _onCard(item, seen: dict) -> bool:
	"""Whether `item` sits on a card that has a face: a panel above it with a border that is glass or filled."""
	parent = item.parentItem()
	if parent is None:
		return False
	known = seen.get(parent)
	if known is None:
		border = getattr(parent, 'border', None)
		fill = getattr(border, '_fill', None)
		alpha = getattr(fill, 'alpha', 1.0) if fill is not None else 0.0
		glass = getattr(border, '_glassed', None)
		known = seen[parent] = bool((isinstance(alpha, (int, float)) and alpha > 0.25) or (glass is not None and glass()) or _onCard(parent, seen))
	return known


def textBoxes(scene) -> List[Tuple[QRectF, float]]:
	"""(ink box in scene coordinates, strength 0..1) of every visible light label that stands on the open sky."""
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import DayLabel
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
	area = scene.sceneRect()
	height = max(1.0, area.height())
	boxes, seen = [], {}
	for item in scene.items():
		if not isinstance(item, Text) or isinstance(item, DayLabel):
			continue  # a day name is a hole cut in the board: clearing the cloud behind it would make a second, bigger one
		try:
			if not item.isVisible() or item.effectiveOpacity() < 0.05 or _onCard(item, seen):
				continue
			box = item.mapRectToScene(item.path().boundingRect())
			if box.isEmpty() or not box.intersects(area):
				continue
			brush = item.brush()
			if brush.style() != Qt.BrushStyle.NoBrush and brush.color().lightnessF() < 0.3:
				continue  # dark ink wants the cloud bright
			size = min(1.0, max(0.0, (box.height() / height - SMALL) / (BIG - SMALL)))
			boxes.append((box, 1.0 - (1.0 - BIG_SHARE) * size))
		except RuntimeError:  # deleted while the dashboard reloads
			continue
	return boxes


def clearing(boxes, area: QRectF, pixels: Tuple[int, int], strength: float, floor: float = 0.0) -> QImage:
	"""The mask as a small picture: alpha = how far the cloud gives way, a soft patch around each box, and `floor` everywhere else."""
	w, h = WIDTH, max(4, round(WIDTH * pixels[1] / max(1, pixels[0])))
	mask = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
	mask.fill(QColor(0, 0, 0, round(255 * strength * floor)))
	p = QPainter(mask)
	p.setRenderHint(QPainter.RenderHint.Antialiasing)
	p.setPen(Qt.PenStyle.NoPen)
	p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)  # patches do not add up where they meet
	kx, ky = w / max(1.0, area.width()), h / max(1.0, area.height())
	reach = area.height() * 0.016  # (the blur below eats into a small patch from all sides)
	for box, share in sorted(boxes, key=lambda b: b[1]):
		grown = box.adjusted(-reach * 1.6, -reach, reach * 1.6, reach)
		r = QRectF((grown.x() - area.x()) * kx, (grown.y() - area.y()) * ky, grown.width() * kx, grown.height() * ky)
		p.setBrush(QColor(0, 0, 0, round(255 * min(1.0, strength * max(share, floor)))))
		p.drawRoundedRect(r, r.height() * 0.4, r.height() * 0.4)
	p.end()
	# down and up again: a cheap wide blur
	small = mask.scaled(max(1, w // 4), max(1, h // 4), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
	return small.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)


def goalImage(ground: QImage) -> QImage:
	"""What bright cloud is brought down to: `ground` a little lighter, held to `GOAL`. A small picture, the ground is a smooth gradient."""
	small = ground.scaled(48, 48, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation).convertToFormat(QImage.Format.Format_RGBA8888)
	rgba = np.frombuffer(small.constBits(), np.uint8).reshape(48, small.bytesPerLine() // 4, 4)[:, :48].astype(np.float32)
	rgb = rgba[..., :3] / 255.0
	rgb = rgb + (1.0 - rgb) * LIFT
	luma = rgb @ LUMA
	rgba[..., :3] = np.clip(rgb * np.minimum(1.0, GOAL / np.maximum(luma, 1e-3))[..., None], 0, 1) * 255
	rgba[..., 3] = 255
	pixels = np.ascontiguousarray(rgba.round().astype(np.uint8))
	return QImage(pixels.data, 48, 48, 48 * 4, QImage.Format.Format_RGBA8888).copy()


def overall(picture: QImage) -> float:
	"""How much all of the cloud gives way, not just that behind text: nothing under a sky with blue in it, up to `CLOSED` under a bright closed one, where
	the patches would show as dark smudges with glaring gaps between them. In steps, so a slow change of sky does not remake the mask every time."""
	small = picture.scaled(32, 32, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation).convertToFormat(QImage.Format.Format_RGBA8888)
	rgb = np.frombuffer(small.constBits(), np.uint8).reshape(32, small.bytesPerLine() // 4, 4)[:, :32, :3].astype(np.float32) / 255.0
	return round(CLOSED * smoothstep(0.42, 0.58, float((rgb @ LUMA).mean())), 1)


def clearText(scene, picture: QImage, ground: QImage, strength: float, kept=None, boxes=None):
	"""Bring the cloud in `picture` (opaque, changed in place) down behind the labels of `scene`. `ground` is the sky without
	cloud at the same size, `boxes` the labels if they are known (`textBoxes`). Returns what was built, to pass as `kept` the next time: it is made again only when a label moved."""
	if boxes is None:
		boxes = textBoxes(scene)
	if not boxes or strength <= 0:
		return kept
	area, floor = scene.sceneRect(), overall(picture)
	step = area.height() / 200.0
	key = (picture.width(), picture.height(), ground.cacheKey(), strength, floor, frozenset((round(b.x() / step), round(b.y() / step), round(b.width() / step), round(b.height() / step), round(s, 1)) for b, s in boxes))
	if kept is None or kept[0] != key:
		# the goal's colours with the mask as their alpha
		veil = QImage(picture.size(), picture.format())
		p = QPainter(veil)
		p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
		p.drawImage(QRectF(veil.rect()), goalImage(ground))
		p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
		p.drawImage(QRectF(veil.rect()), clearing(boxes, area, (picture.width(), picture.height()), strength, floor))
		p.end()
		kept = (key, veil)
	p = QPainter(picture)
	p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Darken)
	p.drawImage(0, 0, kept[1])
	p.end()
	return kept
