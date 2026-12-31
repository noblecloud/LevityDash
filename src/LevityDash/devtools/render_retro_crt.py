#!/usr/bin/env python
"""Dev-only: the CRT (task 75) persistence and fade pictures, plus its repaint cost.

    python src/LevityDash/devtools/render_retro_crt.py [--out-dir DIR]

Reads the gallery `docs/design-references/retro-crt.levity` with scenario `retro-crt` and writes:

- `retro-crt-persistence.png`: the pressure trace 0.4 s after a change at persistence 0s, 0.5s
  and 1.2s (an old-trace flipbook frame with falling alpha);
- `retro-crt-fade.png`: a frame strip of the green scope after its source stops, the trace
  frozen and pulled to the flat baseline over 1.2 s (frames at 0, 0.24, 0.48, 0.72, 0.96, 1.2 s);
- prints the measured flipbook repaint time for eight fading traces and the current one, with
  the cached bezel picture, at the gallery tile size.

The whole board (`retro-crt.png`) is `render_dashboard.py` over the same dashboard and scenario.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

HERE = Path(__file__).resolve()
ROOT = HERE.parents[3]
SRC = ROOT / 'src'
if str(HERE.parent) not in sys.path:
	sys.path.insert(0, str(HERE.parent))
from _seed import seedEnvironment

seedEnvironment(['render_retro_crt.py', '--scenario', 'retro-crt'])
if str(SRC) not in sys.path:
	sys.path.insert(0, str(SRC))

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter

from LevityDash.devtools._boot import boot, named_items, shutdown
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro import crt as crtModel

DEFAULT_OUT = ROOT / 'docs' / 'design-references'
DARK = QColor('#0d0c0b')
INK = QColor('#d8d2c6')
MUTED = QColor('#8f887c')


def paint_item(item, scale: float = 1.0) -> QImage:
	rect = item.sceneBoundingRect()
	width, height = max(2.0, rect.width()), max(2.0, rect.height())
	image = QImage(max(1, int(round(width * scale))), max(1, int(round(height * scale))),
	               QImage.Format.Format_ARGB32)
	image.fill(DARK)
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
	painter.scale(scale, scale)
	item.drawInto(painter, QRectF(0, 0, width, height))
	painter.end()
	return image


def strip(frames: list, labels: list, title: str, path: Path, scale: float = 1.0) -> None:
	padding = 18
	gap = 14
	header = 66
	labelH = 28
	widths = [frame.width() for frame in frames]
	heights = [frame.height() for frame in frames]
	W = padding * 2 + sum(widths) + gap * (len(frames) - 1)
	H = header + max(heights) + labelH + padding
	image = QImage(W, H, QImage.Format.Format_ARGB32)
	image.fill(DARK)
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
	painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
	titleFont = QFont()
	titleFont.setPixelSize(20)
	titleFont.setWeight(QFont.Weight.DemiBold)
	painter.setFont(titleFont)
	painter.setPen(INK)
	painter.drawText(QRectF(padding, 10, W - padding * 2, 30), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), title)
	labelFont = QFont()
	labelFont.setPixelSize(15)
	x = padding
	for frame, label in zip(frames, labels):
		painter.drawImage(x, header, frame)
		painter.setFont(labelFont)
		painter.setPen(MUTED)
		painter.drawText(QRectF(x, header + frame.height() + 4, frame.width(), labelH),
		                 int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter), label)
		x += frame.width() + gap
	painter.end()
	image.save(str(path))
	print(f'wrote {path}')


def main() -> int:
	parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument('--out-dir', default=str(DEFAULT_OUT))
	args = parser.parse_args()
	out = Path(args.out_dir)
	out.mkdir(parents=True, exist_ok=True)

	freeze = datetime.fromisoformat('2026-12-31T00:00:00').astimezone()
	app, dashboard = boot(
		levity=str(DEFAULT_OUT / 'retro-crt.levity'), size=(1440, 900), settle=6.0, freeze=freeze,
	)
	try:
		items = named_items(dashboard.scene)
		scope = items.get('green-scope')
		if scope is None or scope.kind != 'crt':
			print('no green-scope CRT item in the gallery', file=sys.stderr)
			return 1

		# -- persistence: the same old-trace snapshot 0.4 s after a change, at three settings --
		scope._tickTime = 500.0
		base = paint_item(scope, scale=2.0)
		state = scope._kindState['crt']
		current = list(state['current']['points']) if state.get('current') else []
		previous = [(x, max(0.0, min(1.0, y + 0.10))) for x, y in current]
		originalLook = dict(scope._look)
		frames, labels = [], []
		for spec, label in (('0s', 'persistence 0s'), ('0.5s', 'persistence 0.5s'), ('1.2s', 'persistence 1.2s')):
			scope._look = dict(originalLook, persistence=spec)
			scope._styleKey = None
			scope._styleCache = None
			persistence = crtModel.parseDuration(spec, 'persistence', allowZero=True)
			age = 0.4 if persistence > 0 else 0.0
			state.update({
				'mode': 'scope',
				'current': {'points': current, 'sig': crtModel.normaliseTrace(current)},
				'snapshots': ([{'when': 500.0 - age, 'points': previous,
				                 'sig': crtModel.normaliseTrace(previous)}] if persistence > 0 else []),
				'staleStart': None, 'staleFade': False,
			})
			scope._tickTime = 500.0
			frames.append(paint_item(scope, scale=2.0))
			labels.append(label)
		strip(frames, labels, 'Phosphor persistence · trace 0.4 s after a change', out / 'retro-crt-persistence.png')

		# -- fade: the source stops, the trace freezes and fades to the baseline over 1.2 s |
		scope._look = originalLook
		scope._styleKey = None
		scope._styleCache = None
		state.update({'mode': 'scope', 'snapshots': [], 'current': {'points': current,
		             'sig': crtModel.normaliseTrace(current)}, 'staleStart': None, 'staleFade': False})
		scope._tickTime = 600.0
		paint_item(scope)
		scope._lastSeen = scope._clockNow() - 10_000
		scope._checkStale()
		fadeFrames, fadeLabels = [], []
		persistence = 1.2
		for i in range(6):
			t = persistence * i / 5.0
			scope._tickTime = 700.0 + t
			fadeFrames.append(paint_item(scope, scale=2.0))
			fadeLabels.append(f'{t:.2f} s' + (' · baseline' if i == 5 else ''))
		strip(fadeFrames, fadeLabels, 'Source stops · stale trace fades to the baseline · persistence 1.2 s',
		      out / 'retro-crt-fade.png')

		# -- cost: eight fading traces + the current one, with the cached bezel picture ----------
		scope._stale = False
		scope._tickTime = 800.0
		state.update({'mode': 'scope', 'current': {'points': current,
		             'sig': crtModel.normaliseTrace(current)}, 'staleStart': None, 'staleFade': False})
		state['snapshots'] = [
			{'when': 800.0 - i * 0.12, 'points': previous, 'sig': crtModel.normaliseTrace(previous)}
			for i in range(8)
		]
		paint_item(scope)                      # warm the bezel picture and glyph cache
		rect = scope.sceneBoundingRect()
		samples = []
		probe = QImage(max(1, int(round(rect.width()))), max(1, int(round(rect.height()))),
		               QImage.Format.Format_ARGB32)
		for _ in range(60):
			probe.fill(DARK)
			painter = QPainter(probe)
			start = time.perf_counter()
			scope.drawInto(painter, QRectF(0, 0, rect.width(), rect.height()))
			samples.append(time.perf_counter() - start)
			painter.end()
		average = sum(samples) / len(samples) * 1000.0
		worst = max(samples) * 1000.0
		share = average * 6.0 / 1000.0 * 100.0   # 6 fps shared tick, one core
		print(f'CRT scope repaint ({rect.width():.0f}x{rect.height():.0f}, 8 fading traces + current, '
		      f'cached bezel): avg {average:.2f} ms, worst {worst:.2f} ms; '
		      f'{share:.1f}% of one core at 6 fps')
	finally:
		shutdown(dashboard)
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
