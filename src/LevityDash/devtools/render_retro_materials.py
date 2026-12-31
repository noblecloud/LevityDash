#!/usr/bin/env python
"""Dev-only: the segment materials (task 69) as a contact sheet, a numitron fade and docs pictures.

    python src/LevityDash/devtools/render_retro_materials.py [--out-dir DIR]

Writes, under `docs/design-references` by default:

- `retro-materials.png`: six materials by three cell sizes (48, 96 and 192 px), all drawing the
  same 16-segment "16" sample from `lib/ui/retro/materials/sample.py`;
- `retro-numitron-fade.png`: a 1 -> 6 change in the numitron material, frames at 0, 120, 200,
  300 and 400 ms (warm 120 ms, cool 400 ms);
- `retro-materials/<name>.png`: one picture per material for the docs table.

Imports the numpy-only material modules directly (without the Qt UI package or a backend), so it
runs headless in a couple of seconds. The materials are the same code the `retro` item bakes.
"""
from __future__ import annotations

import argparse
import os
import sys
import types
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]            # src/LevityDash
SRC = ROOT.parent                 # src

# Load `LevityDash.lib.ui.<subpackage>` without running the UI/__init__.py (which starts Qt and a
# backend connection): a dummy parent package with a path is enough for the numpy modules.
if str(SRC) not in sys.path:
	sys.path.insert(0, str(SRC))
for _name, _path in (('LevityDash', ROOT), ('LevityDash.lib', ROOT / 'lib'), ('LevityDash.lib.ui', ROOT / 'lib' / 'ui')):
	if _name not in sys.modules:
		_module = types.ModuleType(_name)
		_module.__path__ = [str(_path)]
		sys.modules[_name] = _module

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter

from LevityDash.lib.ui.retro import materials
from LevityDash.lib.ui.retro.materials import common, sample

SIX = ('led', 'vfd', 'numitron', 'plasma', 'lcd', 'bubble-led')
TITLES = {
	'led': 'LED',
	'vfd': 'VFD',
	'numitron': 'Numitron',
	'plasma': 'Plasma',
	'lcd': 'Old LCD',
	'bubble-led': 'Bubble LED',
}
NOTES = {
	'led': 'flat bars, soft bloom',
	'vfd': 'teal phosphor, mesh, filament',
	'numitron': 'filaments: 120 ms up, 400 down',
	'plasma': 'orange dots-in-a-bar, halo',
	'lcd': 'dark on pale, ghost, shadow',
	'bubble-led': 'red dots under a dome lens',
}
SIZES = (48, 96, 192)
ASPECT = 0.62
GAP = 0.06


def qimage(array: np.ndarray) -> QImage:
	data = (np.clip(np.nan_to_num(array), 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
	h, w = data.shape[:2]
	return QImage(data.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()


def compose(name: str, text: str, height: int, settings=None, *, cellMasks=None, ghostOpacity=0.28,
            background='#0d0c0b', margin=None) -> np.ndarray:
	"""One row of 16-segment cells in a material, on a dark ground, as a premultiplied array."""
	width = max(4, int(round(height * ASPECT)))
	gap = max(1, int(round(height * GAP)))
	pairs = cellMasks if cellMasks is not None else [sample.masks(ch, width, height) for ch in text]
	pad = materials.padding(name, height)
	padL, padT, padR, padB = pad
	if margin is None:
		margin = max(pad) + max(4, int(round(height * 0.04)))
	coreW = len(pairs) * width + (len(pairs) - 1) * gap
	coreH = height
	W = coreW + 2 * margin
	H = coreH + 2 * margin
	canvas = np.zeros((H, W, 4), np.float32)
	bg = QColor(background)
	canvas[..., :3] = np.asarray([bg.redF(), bg.greenF(), bg.blueF()], np.float32)
	canvas[..., 3] = 1.0
	paper = materials.paper(name, width, height, settings)
	layers = []
	for index, (lit, unlit) in enumerate(pairs):
		litPic, ghostPic = materials.render(name, lit, unlit, height, settings)
		x = margin + index * (width + gap) - padL
		y = margin - padT
		layers.append((x, y, pad[0], pad[1], paper, ghostPic, litPic))
	for x, y, pl, pt, _paper, ghostPic, litPic in layers:
		_place(canvas, _paper, x, y)
	for x, y, pl, pt, _paper, ghostPic, litPic in layers:
		if ghostOpacity > 0:
			_place(canvas, ghostPic * ghostOpacity, x, y)
	for x, y, pl, pt, _paper, ghostPic, litPic in layers:
		_place(canvas, litPic, x, y)
	return np.clip(canvas, 0, 1)


def _place(canvas: np.ndarray, picture: np.ndarray, x: int, y: int) -> None:
	h, w = picture.shape[:2]
	H, W = canvas.shape[:2]
	x0, y0 = max(0, x), max(0, y)
	x1, y1 = min(W, x + w), min(H, y + h)
	if x1 <= x0 or y1 <= y0:
		return
	src = picture[y0 - y:y1 - y, x0 - x:x1 - x]
	dst = canvas[y0:y1, x0:x1]
	canvas[y0:y1, x0:x1] = common.over(src, dst)


def _drawText(painter: QPainter, x: float, y: float, text: str, size: int = 14, colour: str = '#b9b2a6',
              bold: bool = False, width: float | None = None, align=Qt.AlignmentFlag.AlignLeft) -> None:
	font = QFont()
	font.setPixelSize(size)
	font.setBold(bold)
	painter.setFont(font)
	painter.setPen(QColor(colour))
	rect = QRectF(x, y, width if width is not None else 2000, size * 1.5)
	painter.drawText(rect, int(align | Qt.AlignmentFlag.AlignVCenter), text)


def contact_sheet(out_dir: Path) -> Path:
	labelW = 270
	gap = 30
	margin = 28
	cols = []
	rowH = 0
	tiles = {}
	for name in SIX:
		for height in SIZES:
			picture = compose(name, '16', height)
			tiles[(name, height)] = picture
			cols_width = picture.shape[1]
			cols.append(cols_width)
			rowH = max(rowH, picture.shape[0])
	colW = max(cols) + gap
	sheetW = margin + labelW + len(SIZES) * colW + margin
	headerH = 88
	rowSpacing = 18
	sheetH = margin + headerH + len(SIX) * (rowH + rowSpacing) + margin
	sheet = QImage(sheetW, sheetH, QImage.Format.Format_RGBA8888_Premultiplied)
	sheet.fill(QColor('#0d0c0b'))
	painter = QPainter(sheet)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
	_drawText(painter, margin, margin - 4, 'Segment materials', size=24, colour='#f0ece2', bold=True)
	_drawText(painter, margin, margin + 28, 'same 16-segment "16" sample · six materials · three cell sizes',
	          size=13, colour='#8f897d')
	for c, height in enumerate(SIZES):
		x = margin + labelW + c * colW
		_drawText(painter, x, margin + 58, f'{height} px', size=13, colour='#b9b2a6', width=colW,
		          align=Qt.AlignmentFlag.AlignHCenter)
	for r, name in enumerate(SIX):
		y = margin + headerH + r * (rowH + rowSpacing)
		_drawText(painter, margin, y + 8, TITLES[name], size=18, colour='#f0ece2', bold=True)
		_drawText(painter, margin, y + 34, f'material: {name}', size=11, colour='#8f897d')
		_drawText(painter, margin, y + 54, NOTES[name], size=11, colour='#a9a397', width=labelW - 12)
		for c, height in enumerate(SIZES):
			picture = tiles[(name, height)]
			qim = qimage(picture)
			x = margin + labelW + c * colW + (colW - qim.width()) // 2
			py = y + (rowH - qim.height()) // 2
			painter.drawImage(x, py, qim)
	painter.end()
	path = out_dir / 'retro-materials.png'
	sheet.save(str(path))
	return path


def per_material(out_dir: Path) -> list[Path]:
	directory = out_dir / 'retro-materials'
	directory.mkdir(parents=True, exist_ok=True)
	paths = []
	for name in SIX:
		picture = compose(name, '16', 150)
		path = directory / f'{name}.png'
		qimage(picture).save(str(path))
		paths.append(path)
	return paths


def numitron_fade(out_dir: Path) -> Path:
	height = 150
	width = max(4, int(round(height * ASPECT)))
	gap = max(1, int(round(height * GAP)))
	old = sample.glyphMask('1', width, height)
	new = sample.glyphMask('6', width, height)
	allBits = sample.allMask(width, height)
	union = np.clip(old + new, 0, 1)
	unlit = np.clip(allBits - union, 0, 1)
	padL, padT, padR, padB = materials.padding('numitron', height)
	margin = max(padL, padT, padR, padB) + max(4, int(round(height * 0.04)))
	frames = [(0.0, '0 ms'), (0.15, '60 ms'), (0.3, '120 ms · warm done'), (0.5, '200 ms'), (0.75, '300 ms'), (1.0, '400 ms · cool done')]
	tiles = []
	paper = materials.paper('numitron', width, height)
	for t, label in frames:
		litPic, ghostPic = materials.transition('numitron', old, new, unlit, height, t)
		canvas = np.zeros((height + 2 * margin, width + 2 * margin, 4), np.float32)
		canvas[..., :3] = np.asarray([0.05, 0.042, 0.036], np.float32)
		canvas[..., 3] = 1.0
		_place(canvas, paper, margin - padL, margin - padT)
		_place(canvas, ghostPic * 0.28, margin - padL, margin - padT)
		_place(canvas, litPic, margin - padL, margin - padT)
		tiles.append((label, qimage(np.clip(canvas, 0, 1))))
	cellW = max(tile.width() for _, tile in tiles) + 18
	cellH = max(tile.height() for _, tile in tiles)
	marginX, headerH, labelH = 28, 64, 26
	sheetW = marginX * 2 + len(tiles) * cellW
	sheetH = headerH + cellH + labelH + marginX
	sheet = QImage(sheetW, sheetH, QImage.Format.Format_RGBA8888_Premultiplied)
	sheet.fill(QColor('#0d0c0b'))
	painter = QPainter(sheet)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
	_drawText(painter, marginX, 14, 'Numitron fade · 1 → 6 · warm 120 ms, cool 400 ms', size=18, colour='#f0ece2', bold=True)
	_drawText(painter, marginX, 38, 'baked frames from the shared pair flipbook (10 frames per change)',
	          size=11, colour='#8f897d')
	for i, (label, tile) in enumerate(tiles):
		x = marginX + i * cellW + (cellW - tile.width()) // 2
		y = headerH
		painter.drawImage(x, y, tile)
		_drawText(painter, marginX + i * cellW, y + cellH + 4, label, size=11, colour='#b9b2a6', width=cellW,
		          align=Qt.AlignmentFlag.AlignHCenter)
	painter.end()
	path = out_dir / 'retro-numitron-fade.png'
	sheet.save(str(path))
	return path


def main() -> int:
	parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument('--out-dir', default=str(ROOT.parents[1] / 'docs' / 'design-references'),
	                    help='where to write the pictures (default: docs/design-references)')
	args = parser.parse_args()
	out_dir = Path(args.out_dir)
	out_dir.mkdir(parents=True, exist_ok=True)
	app = QGuiApplication(sys.argv[:1])  # noqa: F841 - needed for fonts in QImage painting
	sheet = contact_sheet(out_dir)
	per = per_material(out_dir)
	fade = numitron_fade(out_dir)
	print(f'wrote {sheet}')
	for path in per:
		print(f'wrote {path}')
	print(f'wrote {fade}')
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
