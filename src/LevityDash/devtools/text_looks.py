#!/usr/bin/env python
"""Dev-only: pictures of the text looks (`lib/ui/textlooks`) without the app.

	python src/LevityDash/devtools/text_looks.py cloud OUT.png [--text "72°,Cloudy"] [--set puff=0.4 ...] [--vary puff=0.2,0.5,0.8]
	    [--light day|golden|overcast|night] [--ground day|golden|overcast|night|black|card|board] [--ink '#fff'] [--axes wght=800,ROND=100] [--height 300]

Without `--ground`/`--light` the sheet shows the first text by day, at golden hour, under overcast and at night, then the same text at the
two sizes a dashboard uses beside the plain letters, on a dark card. `--vary` makes one labelled row per value instead. Prints how long each took.
"""
import argparse
import importlib.util
import os
import sys
import time
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath

spec = importlib.util.spec_from_file_location('textlooks', ROOT / 'lib/ui/textlooks/__init__.py', submodule_search_locations=[str(ROOT / 'lib/ui/textlooks')])
looks = importlib.util.module_from_spec(spec)
sys.modules['textlooks'] = looks
spec.loader.exec_module(looks)

LIGHTS = {
	'day': looks.Lit(),
	'golden': looks.Lit((-0.86, -0.30, 0.41), (1.0, 0.55, 0.28), (0.84, 0.83, 1.0), 0.8, 0.0),
	'overcast': looks.Lit((-0.2, -0.75, 0.63), (0.90, 0.95, 1.0), (0.86, 0.92, 1.0), 0.8, 1.0),
	'night': looks.Lit((0.5, -0.62, 0.6), (0.78, 0.84, 1.0), (0.59, 0.73, 1.0), 0.0, 0.0),
}
GROUNDS = {'day': ('#2c60a8', '#7fa6cf'), 'golden': ('#3d4d86', '#d79a7c'), 'overcast': ('#6d7884', '#98a2ab'), 'night': ('#070b18', '#152038'), 'black': ('#000', '#000')}


def font(axes: dict, family=None) -> QFont:
	if family is None or family.endswith('.ttf'):
		path = family or str(ROOT / 'resources/fonts/Allo/AlloVariable.ttf')
		family = QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(path))[0]
	made = QFont(family)
	made.setPixelSize(1000)
	made.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
	for axis, value in axes.items():
		if axis == 'wght':
			made.setWeight(QFont.Weight(round(value)))
		made.setVariableAxis(QFont.Tag(axis), value)
	return made


def outline(text: str, height: float, axes: dict, family=None) -> QPainterPath:
	"""The text's outline, scaled so that a figure is `height` pixels tall, with its box at the origin."""
	f = font(axes, family)
	four, path = QPainterPath(), QPainterPath()
	four.addText(QPointF(0, 0), f, '4')
	path.addText(QPointF(0, 0), f, text)
	path.setFillRule(Qt.FillRule.WindingFill)
	from PySide6.QtGui import QTransform
	scale = height / four.boundingRect().height()
	path = QTransform.fromScale(scale, scale).map(path)
	box = path.boundingRect()
	path.translate(-box.left(), -box.top())
	return path


def _overlay(out, extras, mask, ink):
	"""A still preview of an overlay look: the plain letters with the sprites set at their homes (the field moves them)."""
	h, w = mask.shape
	canvas = np.zeros_like(out)
	canvas[..., :3] = np.asarray(ink, np.float32)[:3] * mask[..., None]
	canvas[..., 3] = mask
	cell, frames = int(extras['cell']), int(extras['frames'])
	homes = extras.get('homes') or []
	for i in range(min(len(homes), max(int(extras.get('count', 0)), 1))):
		frame = i % max(frames, 1)
		patch = out[:cell, frame * cell:(frame + 1) * cell]
		hx, hy = homes[i]
		x0, y0 = int(round(hx - cell / 2)), int(round(hy - cell / 2))
		x1, y1 = x0 + cell, y0 + cell
		if x0 < 0 or y0 < 0 or x1 > w or y1 > h:
			continue
		canvas[y0:y1, x0:x1] = looks.over(patch, canvas[y0:y1, x0:x1])
	return canvas


CAST_KEYS = ('cast', 'cast-softness', 'cast-color', 'cast-strength')


def draw(name: str, path: QPainterPath, height: float, light, ink: str, settings: dict, seed=1, cast: dict = None) -> tuple:
	"""The look as a QImage, where its corner is relative to the text's box, and the milliseconds it took."""
	look = looks.load(name)
	left, top, right, bottom = (r * height for r in look.REACH)
	if cast and cast.get('cast', 0) > 0 and getattr(look, 'CAST', False):
		blur = (3.0 * cast.get('cast-softness', 0.08) + 0.02) * height
		left += blur
		right += blur
		top += blur
		bottom += blur + cast['cast'] * height
	left, top, right, bottom = (round(v) + 2 for v in (left, top, right, bottom))
	box = path.boundingRect()
	w, h = int(box.width()) + left + right + 1, int(box.height()) + top + bottom + 1
	image = QImage(w, h, QImage.Format.Format_Alpha8)
	image.fill(0)
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	painter.translate(left, top)
	painter.fillPath(path, Qt.GlobalColor.white)
	painter.end()
	mask = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())[:, :w].astype(np.float32) / 255
	colour = QColor(ink)
	start = time.perf_counter()
	out = look.render(looks.Canvas(mask, float(height), colour.getRgbF()[:3], light, seed), **{**{k: v[0] for k, v in look.SETTINGS.items()}, **settings})
	took = (time.perf_counter() - start) * 1000
	extras = None
	if isinstance(out, tuple):
		out, extras = out
	assert out.shape == (h, w, 4), out.shape
	assert np.isfinite(out).all()
	if extras is not None:
		out = _overlay(out, extras, mask, colour.getRgbF()[:3])
	if cast and cast.get('cast', 0) > 0 and getattr(look, 'CAST', False):
		shadow = QColor(cast.get('cast-color') or '#000000')
		if not shadow.isValid():
			raise SystemExit(f'cast-color is not a colour: {cast.get("cast-color")!r}')
		out = looks.castShadow(np.nan_to_num(out), cast['cast'], cast.get('cast-softness', 0.08), shadow.getRgbF()[:3],
		                       cast.get('cast-strength', 1.0), float(height))
	data = (np.clip(out, 0, 1) * 255 + 0.5).astype(np.uint8)
	edge = max(data[0, :, 3].max(), data[-1, :, 3].max(), data[:, 0, 3].max(), data[:, -1, 3].max())
	if edge > 3:
		print(f'  warning: {name} is cut off at the edge of its picture (alpha {edge}); raise REACH')
	return QImage(data.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy(), QPointF(-left, -top), took


def ground(painter: QPainter, box: QRectF, name: str):
	if name == 'board' or name.endswith('.png'):
		picture = QImage('/mnt/project-files/day-board.png' if name == 'board' else name)
		painter.drawImage(box, picture, QRectF(picture.width() * 0.3, picture.height() * 0.2, box.width(), box.height()))
		return
	card = name == 'card'
	a, b = GROUNDS['night' if card else name]
	gradient = QLinearGradient(box.topLeft(), box.bottomLeft())
	gradient.setColorAt(0, QColor(a))
	gradient.setColorAt(1, QColor(b))
	painter.fillRect(box, gradient)
	if card:
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(QColor(255, 255, 255, 20))
		painter.drawRoundedRect(box.adjusted(16, 16, -16, -16), 18, 18)


def main():
	ask = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	ask.add_argument('look', choices=looks.LOOKS)
	ask.add_argument('out')
	ask.add_argument('--text', default='72°,38%')
	ask.add_argument('--set', nargs='*', default=[])
	ask.add_argument('--vary')
	ask.add_argument('--light', choices=LIGHTS)
	ask.add_argument('--ground')
	ask.add_argument('--ink', default='#ffffff')
	ask.add_argument('--axes', default='wght=800,ROND=100')
	ask.add_argument('--font')
	ask.add_argument('--height', type=int, default=300)
	args = ask.parse_args()
	app = QGuiApplication(sys.argv[:1])

	def number(value):
		try:
			return float(value)
		except ValueError:
			return value

	settings = {k: number(v) for k, v in (pair.split('=') for pair in args.set)}
	axes = {k: float(v) for k, v in (pair.split('=') for pair in args.axes.split(','))}
	texts = args.text.split(',')
	cells = []  # label, light, ground, [(text, height, plain)], settings
	if args.vary:
		key, values = args.vary.split('=')
		for value in values.split(','):
			cells.append((f'{key} {value}', args.light or 'day', args.ground or args.light or 'day', [(texts[0], args.height, False)], {**settings, key: number(value)}))
	elif args.light or args.ground:
		for text in texts:
			cells.append(('', args.light or 'day', args.ground or args.light or 'day', [(text, args.height, False)], settings))
	else:
		for light in LIGHTS:
			cells.append((light, light, light, [(texts[0], args.height, False)], settings))
		for text in texts:
			cells.append(('two sizes, beside plain letters', 'day', 'card', [(text, 110, False), (text, 110, True), (text, 40, False), (text, 40, True)], settings))
	wide, tall = 960, round(args.height * 1.75)
	sheet = QImage(wide * 2, tall * ((len(cells) + 1) // 2), QImage.Format.Format_RGB32)
	sheet.fill(0)
	painter = QPainter(sheet)
	painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
	for index, (label, light, back, items, chosen) in enumerate(cells):
		box = QRectF(index % 2 * wide, index // 2 * tall, wide, tall)
		painter.save()
		painter.setClipRect(box)
		ground(painter, box, back)
		paths = [(outline(t, h, axes, args.font), h, p) for t, h, p in items]
		if len(paths) == 1:
			spots = [box.center() - paths[0][0].boundingRect().center()]
		else:
			spots = [QPointF(box.left() + 60 + (wide / 2 - 20) * (i % 2), box.top() + tall * (0.22 if i < 2 else 0.68)) for i in range(4)]
		for (path, height, simple), at in zip(paths, spots):
			if simple:
				painter.save()
				painter.translate(at)
				painter.fillPath(path, QColor(args.ink))
				painter.restore()
				continue
			cast = {k: chosen[k] for k in CAST_KEYS if k in chosen}
			picture, corner, took = draw(args.look, path, height, LIGHTS[light], args.ink,
			                              {k: v for k, v in chosen.items() if k not in CAST_KEYS}, cast=cast or None)
			painter.drawImage((at + corner).toPoint(), picture)
			print(f'{label or light:10s} {height:4d} px  {picture.width()}x{picture.height()}  {took:6.0f} ms')
		if label:
			small = QFont('DejaVu Sans')
			small.setPixelSize(18)
			painter.setFont(small)
			painter.setPen(QColor(255, 255, 255, 170))
			painter.drawText(QPointF(box.left() + 14, box.top() + 26), label)
		painter.restore()
	painter.end()
	sheet.save(args.out)


if __name__ == '__main__':
	main()
