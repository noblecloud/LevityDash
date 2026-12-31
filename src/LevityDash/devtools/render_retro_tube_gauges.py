#!/usr/bin/env python
"""Dev-only: the tube gauges (task 71) as a contact sheet and an edge-lit fade strip.

    python src/LevityDash/devtools/render_retro_tube_gauges.py [--out-dir DIR]

Writes, under `docs/design-references` by default:

- `retro-tube-gauges.png`: the magic eye at 0, 25, 50, 75 and 100; the dekatron's ten
  positions going around once plus 60-step seconds; edge-lit digits and symbols;
- `retro-edge-lit-fade.png`: an edge-lit 1 -> 7 digit change, the six pair-flipbook frames
  at 0, 50, 100, 150, 200 and 250 ms.

Draws the kind classes directly (no dashboard or backend) with the same drawing code the
`retro` item bakes.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('LEVITY_LOG_PLAIN', '1')

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]            # src/LevityDash
SRC = ROOT.parent                 # src
DEVTOOLS = HERE.parent
if str(DEVTOOLS) not in sys.path:
	sys.path.insert(0, str(DEVTOOLS))
if str(SRC) not in sys.path:
	sys.path.insert(0, str(SRC))

# The app's config seed keeps the UI import from needing a real profile; this script never
# boots the dashboard, it only uses the retro kind drawing code.
os.environ.setdefault('LEVITYDASH_CONFIG_DEBUG', '1')
os.environ.setdefault('LEVITYDASH_CONFIG_SEED', str(HERE.parent / 'design-seed'))

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.kinds.dekatron import DEKATRON
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.kinds.edge_lit import EDGE_LIT
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.kinds.eye import EYE, closedFraction

BG = QColor('#12100d')
INK = QColor('#f0ece2')
MUTED = QColor('#9a9387')
RULE = QColor('#3a352d')


def styleFor(kind, upClose=True, **look):
	table = kind.table()
	style = kind.resolveStyle(kind.normalizeLook(look, table), table, upClose)
	style['daylight'] = 0.15
	style['night'] = 0.85
	style['tint'] = [1.0, 1.0, 1.0]
	return table, style


def drawText(painter: QPainter, x: float, y: float, text: str, size: int = 14, colour: QColor = MUTED,
             bold: bool = False, align=Qt.AlignmentFlag.AlignLeft) -> None:
	font = QFont()
	font.setPixelSize(size)
	font.setBold(bold)
	painter.setFont(font)
	painter.setPen(colour)
	painter.drawText(QRectF(x, y, 2000, size * 1.5), int(align | Qt.AlignmentFlag.AlignVCenter), text)


def drawEye(painter: QPainter, rect: QRectF, value: float, **look) -> None:
	table, style = styleFor(EYE, True, **look)
	closed = closedFraction(value, style['range'], style['close-on'])
	EYE._paintFace(painter, rect, closed, style, {'flicker': 0.0, 'ghost': 0.5}, True, 'normal')


def drawDekatron(painter: QPainter, rect: QRectF, steps: int, pos: int, **look) -> None:
	table, style = styleFor(DEKATRON, True, **look)
	flaws = {'ghost': 0.5, 'flicker': 0.0}
	DEKATRON._paintBase(painter, rect, steps, style, flaws, True)
	DEKATRON._paintGlow(painter, rect, steps, pos, style, flaws, True)


def drawEdge(painter: QPainter, rect: QRectF, glyph: str, state: str = 'lit', **look) -> None:
	table, style = styleFor(EDGE_LIT, True, **look)
	EDGE_LIT.drawCell(painter, rect, glyph, state, style, {'ghost': 0.5, 'flicker': 0.0}, table, True)


def contactSheet() -> QImage:
	W, H = 1600, 860
	image = QImage(W, H, QImage.Format.Format_ARGB32)
	image.fill(BG)
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
	painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
	drawText(painter, 48, 34, 'Retro tube gauges', size=28, colour=INK, bold=True)
	drawText(painter, 48, 72, 'kind: eye · dekatron · edge-lit — baked pictures on the retro model (task 71)', size=14)

	# Magic eye: 0, 25, 50, 75, 100.
	drawText(painter, 48, 122, 'Magic eye · close-on: rise · 0, 25, 50, 75, 100', size=15, colour=INK)
	eyeLook = {'range': [0, 100], 'close-on': 'rise', 'colour': '#86ff6a', 'glass': True, 'bezel': 'brass'}
	for i, value in enumerate((0, 25, 50, 75, 100)):
		x = 48 + i * 238
		drawEye(painter, QRectF(x, 158, 200, 200), value, **eyeLook)
		drawText(painter, x + 86, 362, f'{value}', size=13, colour=MUTED)
	painter.setPen(RULE)
	painter.drawLine(48, 398, W - 48, 398)

	# Dekatron: ten positions going around once, then 60-step seconds.
	drawText(painter, 48, 426, 'Dekatron · steps 10, positions 0–9 going around once', size=15, colour=INK)
	dekLook = {'colour': '#ff7a3d', 'trail': 0.4, 'glow': 0.55, 'bezel': 'none'}
	for pos in range(10):
		x = 48 + pos * 122
		drawDekatron(painter, QRectF(x, 460, 104, 104), 10, pos, **dekLook)
		drawText(painter, x + 52, 568, str(pos), size=12, colour=MUTED)
	drawText(painter, 1310, 426, 'steps 60', size=15, colour=INK)
	secLook = {'colour': '#ff7a3d', 'trail': 0.4, 'glow': 0.6, 'bezel': 'brass'}
	for i, value in enumerate((15, 30, 42)):
		x = 1300 + i * 86
		drawDekatron(painter, QRectF(x, 484, 78, 78), 60, value, **secLook)
		drawText(painter, x + 39, 568, str(value), size=12, colour=MUTED)
	painter.setPen(RULE)
	painter.drawLine(48, 596, W - 48, 596)

	# Edge-lit: digits, symbols and an unlit / ghost state.
	drawText(painter, 48, 622, 'Edge-lit acrylic · digits, symbols, ghost and box', size=15, colour=INK)
	edgeLook = {'colour': '#d8efff', 'glow': 0.55, 'edge': '#7fd8ff'}
	x = 48
	for ch in '0123456789':
		drawEdge(painter, QRectF(x, 656, 68, 130), ch, **edgeLook)
		drawText(painter, x + 34, 792, ch, size=11, colour=MUTED)
		x += 74
	x += 22
	for ch in '+-.,/%°':
		drawEdge(painter, QRectF(x, 656, 68, 130), ch, **edgeLook)
		drawText(painter, x + 34, 792, ch, size=11, colour=MUTED)
		x += 74
	x += 26
	drawEdge(painter, QRectF(x, 656, 68, 130), '8', state='ghost', **edgeLook)
	drawText(painter, x + 34, 792, 'ghost', size=11, colour=MUTED)
	x += 74
	drawEdge(painter, QRectF(x, 656, 68, 130), 'box', state='box', **edgeLook)
	drawText(painter, x + 34, 792, 'box', size=11, colour=MUTED)
	painter.end()
	return image


def fadeStrip() -> QImage:
	W, H = 1180, 330
	image = QImage(W, H, QImage.Format.Format_ARGB32)
	image.fill(BG)
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
	painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
	drawText(painter, 48, 28, 'Edge-lit acrylic · 1 → 7 digit change', size=24, colour=INK, bold=True)
	drawText(painter, 48, 62, 'six pair-flipbook frames · fade over 0.25 s', size=13)
	table, style = styleFor(EDGE_LIT, True, colour='#d8efff', glow=0.55, edge='#7fd8ff')
	frames = 6
	for i in range(frames):
		t = i / (frames - 1)
		x = 48 + i * 184
		rect = QRectF(x, 92, 150, 180)
		painter.save()
		EDGE_LIT.drawTransitionFrame(painter, rect, '1', '7', t, style, {'ghost': 0.5, 'flicker': 0.0}, table, True)
		painter.restore()
		drawText(painter, x, 280, f'{round(t * 250):>3} ms', size=12, colour=MUTED)
	painter.end()
	return image


def main() -> int:
	parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument('--out-dir', default=str(ROOT.parents[1] / 'docs' / 'design-references'))
	args = parser.parse_args()
	out = Path(args.out_dir)
	out.mkdir(parents=True, exist_ok=True)
	started = time.time()
	sheet = contactSheet()
	fade = fadeStrip()
	assert sheet.save(str(out / 'retro-tube-gauges.png'), 'PNG')
	assert fade.save(str(out / 'retro-edge-lit-fade.png'), 'PNG')
	print(f'wrote {out / "retro-tube-gauges.png"} and {out / "retro-edge-lit-fade.png"} ({time.time() - started:.1f}s)')
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
