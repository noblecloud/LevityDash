#!/usr/bin/env python
"""Dev-only: check pictures for the split-flap board and rolling drums (task 73).

    python src/LevityDash/devtools/render_retro_flap_drums.py [--out-dir DIR]

Writes, under `docs/design-references` by default:

- `retro-flap-frames.png`: an A to F change (5 flips, all 5 frames of each) and an F to A change
  (21 flips, the mid frame of each), both on the `alphabet` card order;
- `retro-drum-carry.png`: the three drum rolls of 199 to 200 (7 frames each) and board snapshots
  showing the carry starting the tens and hundreds drums early;
- `retro-flap-clatter.png`: a full-board change on 8 cells with `lag: 0` and `lag: 0.4`
  (seeded delays), snapshots across the clatter.

It imports the kinds directly (no app boot), like `render_retro_materials.py`, so it runs headless
in a couple of seconds.
"""
from __future__ import annotations

import argparse
import math
import os
import sys
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]            # src/LevityDash
SRC = ROOT.parent                 # src

if str(SRC) not in sys.path:
	sys.path.insert(0, str(SRC))

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.glyphs import loadTable
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.kinds.drum import DRUM
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.kinds.flap import FLAP
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.model import cellRandom

BG = QColor('#15130f')
SHEET = QColor('#0d0c0b')
INK = QColor('#e8e2d4')
MUTED = QColor('#8f8878')


def _app():
	app = QGuiApplication.instance()
	if app is None:
		app = QGuiApplication(['render-retro-flap-drums'])
	return app


def _sheet(width: int, height: int, title: str, subtitle: str) -> tuple:
	image = QImage(width, height, QImage.Format.Format_ARGB32)
	image.fill(SHEET)
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
	painter.setPen(INK)
	font = QFont('Roboto')
	font.setPixelSize(22)
	font.setWeight(QFont.Weight.DemiBold)
	painter.setFont(font)
	painter.drawText(24, 36, title)
	small = QFont('Roboto')
	small.setPixelSize(13)
	painter.setFont(small)
	painter.setPen(MUTED)
	painter.drawText(24, 58, subtitle)
	return image, painter


def _label(painter: QPainter, x: float, y: float, text: str, size: int = 12, color=INK) -> None:
	font = QFont('Roboto')
	font.setPixelSize(size)
	font.setWeight(QFont.Weight.Medium)
	painter.setFont(font)
	painter.setPen(color)
	painter.drawText(int(x), int(y), str(text))


def _cell(painter: QPainter, kind, table, style, flaws, x: float, y: float, w: float, h: float,
          old: str, new: str, t: float, upClose: bool = True) -> None:
	rect = QRectF(x, y, w, h)
	painter.save()
	# A board tile behind each cell so the card/window stands out on the sheet.
	painter.setPen(Qt.PenStyle.NoPen)
	painter.setBrush(BG)
	painter.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), 5, 5)
	if old == new or t is None:
		kind.drawCell(painter, rect, new, 'lit', style, flaws, table, upClose)
	elif t <= 0.0:
		kind.drawCell(painter, rect, old, 'lit', style, flaws, table, upClose)
	elif t >= 1.0:
		kind.drawCell(painter, rect, new, 'lit', style, flaws, table, upClose)
	else:
		kind.drawTransitionFrame(painter, rect, old, new, t, style, flaws, table, upClose)
	painter.restore()


def _render_flap_frames(out: Path) -> None:
	table = loadTable('flap')
	look = FLAP.normalizeLook({'sequence': 'alphabet', 'speed': 0.07, 'frames': 5}, table)
	style = FLAP.resolveStyle(look, table, True)
	flaws = {key: 0.0 for key in ('ghost', 'lag', 'uneven', 'flicker', 'dust', 'wear', 'dead', 'tilt')}
	width, height = 1650, 900
	image, painter = _sheet(width, height, 'Split flap · A to F and F to A',
	                        'kind: flap, sequence: alphabet, frames: 5 — A→F plays 5 flips; F→A wraps round for 21 flips')
	AtoF = FLAP.transitionPath(look, table, 'A', 'F')
	FtoA = FLAP.transitionPath(look, table, 'F', 'A')

	def strip(path: list, framesPerFlip: int, y: float, cw: float, ch: float, label: str) -> None:
		_label(painter, 24, y - 12, label, 14, INK)
		x = 24.0
		gap = 8.0
		for flip in range(len(path) - 1):
			old, new = path[flip], path[flip + 1]
			_label(painter, x + 2, y + ch + 15, f'{old}→{new}', 11, MUTED)
			for frame in range(framesPerFlip):
				t = frame / max(1, framesPerFlip - 1)
				_cell(painter, FLAP, table, style, flaws, x, y, cw, ch, old, new, t, True)
				x += cw + gap
			x += 6.0

	strip(AtoF, 5, 90, 48, 74, 'A → F · 5 flips, every frame (t = 0, ¼, ½, ¾, 1 per card)')
	# F to A: 21 flips; one mid-flip frame per card shows the whole sequence without 105 cells.
	y = 330
	_label(painter, 24, y - 12, 'F → A · 21 flips, the mid frame (t = ½) of each card', 14, INK)
	x = 24.0
	for flip in range(len(FtoA) - 1):
		old, new = FtoA[flip], FtoA[flip + 1]
		_cell(painter, FLAP, table, style, flaws, x, y, 42, 66, old, new, 0.5, True)
		if flip % 3 == 0:
			_label(painter, x + 2, y + 82, f'{old}→{new}', 10, MUTED)
		x += 50.0
	# Final resting card and a count note.
	x = 24.0
	y = 560
	_label(painter, 24, y - 12, 'F → A · rests on A after 21 flips (flip count from the card order)', 14, INK)
	_cell(painter, FLAP, table, style, flaws, x, y, 70, 108, 'A', 'A', 1.0, True)
	_label(painter, x + 2, y + 124, 'A (rest)', 11, MUTED)
	_label(painter, x + 120, y + 40, f'flip distance A→F = {len(AtoF) - 1}   F→A = {len(FtoA) - 1}', 15, INK)
	_label(painter, x + 120, y + 64, 'Each flip is 5 frames at 0.07 s in this look; the shared pair flipbook bakes one pair once.', 12, MUTED)
	painter.end()
	image.save(str(out / 'retro-flap-frames.png'))
	print('wrote', out / 'retro-flap-frames.png')


def _render_drum_carry(out: Path) -> None:
	table = loadTable('drum')
	look = DRUM.normalizeLook({'speed': 0.2, 'frames': 7, 'carry': True, 'motion': 'spring'}, table)
	style = DRUM.resolveStyle(look, table, True)
	flaws = {key: 0.0 for key in ('ghost', 'lag', 'uneven', 'flicker', 'dust', 'wear', 'dead', 'tilt')}
	width, height = 1200, 820
	image, painter = _sheet(width, height, 'Rolling drums · carry across 199 to 200',
		'kind: drum, brass windows, motion: spring, carry: true — the carry starts the tens and hundreds drums early')
	oldText, newText = '199', '200'
	rows = ((0, 'hundreds 1→2'), (1, 'tens 9→0'), (2, 'ones 9→0'))
	y = 95.0
	cw, ch = 76, 112
	for index, label in rows:
		_label(painter, 24, y - 10, label, 13, INK)
		x = 150.0
		for frame in range(7):
			t = frame / 6.0
			_cell(painter, DRUM, table, style, flaws, x, y, cw, ch, oldText[index], newText[index], t, True)
			if frame in (0, 6):
				_label(painter, x + 22, y + ch + 16, 't=0' if frame == 0 else 't=1', 10, MUTED)
			x += cw + 10
		y += ch + 42
	# Board snapshots with carry delays.
	usesOld = tuple((c, 'lit', None) for c in oldText)
	usesNew = tuple((c, 'lit', None) for c in newText)
	delays = DRUM.transitionDelays(look, table, usesOld, usesNew)
	duration = DRUM.transitionDuration(look)
	y = 550.0
	_label(painter, 24, y - 12, 'Board snapshots across the carry (delays from transitionDelays: 0, 0.144 s, 0.288 s)', 13, INK)
	times = (0.0, 0.08, 0.16, 0.24, 0.32, 0.40, 0.48, 0.56)
	x0 = 24.0
	sw, sh = 58, 88
	for sx, moment in enumerate(times):
		x = x0 + sx * 138.0
		_label(painter, x, y + sh + 18, f'{moment:.2f}s', 11, MUTED)
		for index in range(3):
			local = (moment - float(delays.get(index, 0.0))) / duration
			if local <= 0:
				_cell(painter, DRUM, table, style, flaws, x + index * (sw + 6), y, sw, sh,
				      oldText[index], newText[index], 0.0, True)
			else:
				_cell(painter, DRUM, table, style, flaws, x + index * (sw + 6), y, sw, sh,
				      oldText[index], newText[index], min(1.0, local), True)
	painter.end()
	image.save(str(out / 'retro-drum-carry.png'))
	print('wrote', out / 'retro-drum-carry.png')


def _render_clatter(out: Path) -> None:
	table = loadTable('flap')
	look = FLAP.normalizeLook({'sequence': 'digits', 'speed': 0.1, 'frames': 4, 'max-active': 8}, table)
	style = FLAP.resolveStyle(look, table, True)
	flaws = {key: 0.0 for key in ('ghost', 'lag', 'uneven', 'flicker', 'dust', 'wear', 'dead', 'tilt')}
	width, height = 1120, 1100
	image, painter = _sheet(width, height, 'Split flap · a full-board clatter with lag 0 and lag 0.4',
		'8 cells 1→2 at 0.1 s each; lag adds seeded per-cell start delays, capped by max-active')
	oldText, newText = '11111111', '22222222'
	times = (0.0, 0.03, 0.06, 0.09, 0.12, 0.16, 0.20, 0.26, 0.32, 0.38, 0.44, 0.52)
	cw, ch = 45, 68
	for section, lag in enumerate((0.0, 0.4)):
		x0 = 24.0 + section * 560.0
		_label(painter, x0, 86, f'lag: {lag:g}', 15, INK)
		seed = 'clatter'
		delays = [lag * cellRandom(f'{seed}:lag', index).random() if lag > 0 else 0.0 for index in range(8)]
		for row, moment in enumerate(times):
			y = 108.0 + row * (ch + 12)
			_label(painter, x0, y + 24, f'{moment:.2f}s', 10, MUTED)
			for index in range(8):
				local = (moment - delays[index]) / 0.1
				x = x0 + 52.0 + index * (cw + 5)
				if local <= 0:
					_cell(painter, FLAP, table, style, flaws, x, y, cw, ch, oldText[index], newText[index], 0.0, True)
				else:
					_cell(painter, FLAP, table, style, flaws, x, y, cw, ch, oldText[index], newText[index],
					      min(1.0, local), True)
	painter.end()
	image.save(str(out / 'retro-flap-clatter.png'))
	print('wrote', out / 'retro-flap-clatter.png')


def main() -> int:
	parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument('--out-dir', default=str(ROOT.parents[1] / 'docs' / 'design-references'))
	args = parser.parse_args()
	_app()
	out = Path(args.out_dir)
	out.mkdir(parents=True, exist_ok=True)
	_render_flap_frames(out)
	_render_drum_carry(out)
	_render_clatter(out)
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
