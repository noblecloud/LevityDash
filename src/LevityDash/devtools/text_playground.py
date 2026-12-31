#!/usr/bin/env python
"""Dev-only: the text playground -- every text effect and look on one real label, live.

    poetry run python src/LevityDash/devtools/text_playground.py
    poetry run python src/LevityDash/devtools/text_playground.py --list
    poetry run python src/LevityDash/devtools/text_playground.py --shot out.png [--effect cloud] [--text "72°"] [--light golden] [--ground card]
    poetry run python src/LevityDash/devtools/text_playground.py --selftest

The preview is a real `Label` on its own stage, edited through the same properties a dashboard writes
(`text`, `font`, `font-axes`, `color`, `text-effect`), so what you see is the board's own painter: the vector
styles (`shadow`, `emboss`, `deboss`, `bevel`, `extrude`, `goo`, `readable`) and the looks
(`cloud`, `water`, `neon`, `moss`, `dirt`, `snow`, `wind`, `wool`, `mercury`, `wood`, `fireflies`, and the `firefly` /
`fairy` aliases) all go through `TextEffectLayer`, `lookpicture` and `fireflies` exactly as on a dashboard.

Every look's controls are built from its module's `SETTINGS` (default, range, wording); the vector styles
share the common keys (`depth`, `softness`, `strength`, `color`, `light`) and the goo's own numbers. The
animation controls drive the real timers on the board: the fireflies field, the goo's wobble/hover frames and
the colon's orbit. The other looks are still pictures on the board (one picture per text, size and light), so
there is nothing to drive and the playground says so.

`--shot`, `--selftest` and `--list` never take the front: macOS runs the process as an accessory app and the
window is never shown on screen (`WA_DontShowOnScreen`). A normal launch shows the window as usual.
"""
import argparse
import copy
import math
import os
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
_PROGRAM_ARGV = None
if __name__ == '__main__':
	# Before the first LevityDash import: keep the playground off the real config (see _studio_env.py). LevityDash
	# parses sys.argv at import time, so keep our own flags to ourselves and remember them for main().
	_PROGRAM_ARGV = sys.argv[1:]
	sys.argv = sys.argv[:1]
	import _studio_env
	_studio_env.prepare()
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import yaml
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontDatabase, QImage, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
	QApplication, QCheckBox, QComboBox, QColorDialog, QFrame, QGraphicsItem, QGraphicsView, QGroupBox,
	QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QSlider, QSplitter, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from LevityDash.devtools._studio_stage import StudioScene, StudioStage, DATA_PRESETS
from LevityDash.lib import facing as facinglib, light as lightlib
from LevityDash.lib.ui import text_effect, textlooks
from LevityDash.lib.ui.colors.color import Color
from LevityDash.lib.ui.font_axes import FontAxes
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Label import Label
from LevityDash.lib.ui.frontends.PySide import lookpicture, fireflies
from LevityDash.lib.ui.frontends.PySide import texteffect as fx
from LevityDash.lib.ui.textlooks import gpu as lookgpu

__all__ = ['EFFECTS', 'GROUNDS', 'LIGHTS', 'Playground', 'catalogue', 'listText', 'main', 'selftest']

#: The preview's own size in scene pixels.
STAGE = (840, 460)
DEFAULT_TEXT = '72°'
DEFAULT_FONT = 'Allo Variable'
DEFAULT_AXES = {'wght': 800, 'ROND': 100}
DEFAULT_SIZE = 70       # text-height, per cent of the label's box
DEFAULT_INK = '#ffffff'
DEFAULT_LIGHT = 'day'
DEFAULT_GROUND = 'day'
DEFAULT_EFFECT = 'shadow'
DEFAULT_FPS = 12.0

STYLE_EFFECTS = tuple(s for s in text_effect.STYLES if s != 'none')
#: Grounds the preview can sit on: the same pair of stops as `devtools/text_looks.py` where they overlap.
GROUNDS = {
	'day': ('#2c60a8', '#7fa6cf'),
	'golden': ('#3d4d86', '#d79a7c'),
	'overcast': ('#6d7884', '#98a2ab'),
	'night': ('#070b18', '#152038'),
	'black': ('#000000', '#000000'),
	'card': ('#070b18', '#152038'),
	'board': ('#0b1220', '#16233a'),
	'grid': ('#0a0a0a', '#0a0a0a'),
}

#: The four lights, as `devtools/text_looks.py` names them, expressed through `lib/light.py` so the real
#: pipeline (which reads the pinned light and sky) sees the same day / golden hour / overcast / night.
LIGHTS = {
	'day': (lightlib.Light(135.0, 45.0, 1.0, 'fixed'), {}),
	'golden': (lightlib.Light(100.0, 10.0, 0.85, 'sun', 8.0), {'direct': 220.0, 'diffuse': 20.0}),
	'overcast': (lightlib.Light(135.0, 40.0, 0.8, 'sun', 40.0), {'direct': 0.0, 'diffuse': 100.0}),
	'night': (lightlib.Light(200.0, 35.0, 0.35, 'moon', -20.0), {'direct': 0.0, 'diffuse': 0.0}),
}

#: The stacked cases: an overlay on a look, an overlay on the plain letters, and vector styles stacked.
STACKED = (
	('moss + fairy (count 8)', [{'style': 'moss'}, {'style': 'fairy', 'count': 8.0}]),
	('cloud + fireflies (count 8)', [{'style': 'cloud'}, {'style': 'fireflies', 'count': 8.0}]),
	('shadow + fireflies (count 8)', [{'style': 'shadow'}, {'style': 'fireflies', 'count': 8.0}]),
	('goo + bevel + shadow', [{'style': 'goo'}, {'style': 'bevel', 'depth': 0.04}, {'style': 'shadow', 'depth': 0.2}]),
)

ORBIT_FIELDS = (('orbit', 0.0, 0.0, 2.0, False), ('orbit-top', 15.0, 0.0, 300.0, True),
                ('orbit-bottom', 60.0, 0.0, 300.0, True), ('orbit-radius', 0.0, 0.0, 6.0, False))

#: The goo's own keys: (section, key, kind, default, low, high, whole, tip). Defaults and limits match
#: `lib/ui/text_effect.py`'s `TextEffect` and `parse`; 0 means "auto" on the keys that follow another number.
GOO_KEYS = (
	('Shape', 'model', 'choice', 'field', ('field', 'ramp'), None, False, 'field adds a pull from every part of the letters; ramp is the older nearest-letter ramp'),
	('Shape', 'spread', 'number', 0.0, 0.0, 0.3, False, 'how far the liquid reaches past the letters, a share of the height (0 follows depth)'),
	('Shape', 'liquidity', 'number', 0.5, 0.0, 1.0, False, 'how readily the letters flow together: 0 stiff, 1 runny'),
	('Shape', 'viscosity', 'number', 0.5, 0.0, 1.0, False, 'how thick it is: 0 watery and crisp, 1 syrup and sluggish'),
	('Shape', 'merge', 'number', 0.0, 0.0, 0.3, False, 'field: how far apart parts still flow together (0 follows liquidity)'),
	('Shape', 'round', 'number', 0.0, 0.0, 0.2, False, 'field: corner and neck rounding (0 follows viscosity)'),
	('Shape', 'erode', 'number', 0.03, 0.0, 0.5, False, 'how far in from the letters the solid core starts'),
	('Finish', 'blur', 'number', 0.0, 0.0, 0.2, False, 'the finish blur, a share of the height (0 follows depth/viscosity on ramp)'),
	('Finish', 'blur-shape', 'choice', 'gaussian', ('box', 'tent', 'gaussian', 'exponential'), None, False, 'the finish blur kernel'),
	('Finish', 'blur-aspect', 'number', 1.0, 0.25, 4.0, False, 'the blur height over width: above 1 it drips downward'),
	('Finish', 'finish-cut', 'number', 0.5, 0.0, 1.0, False, 'where the threshold after the finish blur cuts (lower keeps more)'),
	('Finish', 'finish-range', 'number', 0.04, 0.005, 1.0, False, 'how wide that threshold is: small crisp, large soft'),
	('Finish', 'smooth', 'number', 0.0, 0.0, 0.2, False, 'a last softening of the edge after the cut'),
	('Finish', 'supersample', 'number', 2, 1, 4, True, 'the picture is built this many times finer and scaled down'),
	('Surface', 'shading', 'choice', 'surface', ('surface', 'strips'), None, False, 'with a bevel: surface lights a rounded height field; strips is the flat bevel'),
	('Surface', 'dome', 'number', 0.0, 0.0, 0.5, False, 'how far in from the edge the surface curves (0 follows the bevel)'),
	('Surface', 'relief', 'number', 0.6, 0.05, 2.0, False, 'how high the dome stands for its width'),
	('Surface', 'gloss', 'number', 0.0, 0.0, 2.0, False, 'the specular highlight strength'),
	('Surface', 'shine', 'number', 0.6, 0.0, 1.0, False, 'how tight the highlight is: 0 satin, 1 pin-point'),
	('Surface', 'rim', 'number', 0.0, 0.0, 2.0, False, 'light at the rounded edge'),
	('Surface', 'ambient', 'number', 0.0, 0.0, 1.0, False, 'lifts the shaded side'),
	('Surface', 'shade', 'number', 0.0, 0.0, 3.0, False, 'how strongly the surface is shaded (0 unset)'),
	('Surface', 'tone', 'colour', '', None, None, False, 'the shaded side colour (empty: derived from the ink)'),
	('Surface', 'core', 'colour', '', None, None, False, 'a colour the middle glows toward (empty: none)'),
	('Surface', 'core-depth', 'number', 0.14, 0.005, 0.5, False, 'how far in from the edge the core colour is reached'),
	('Surface', 'core-amount', 'number', 1.0, 0.0, 1.0, False, 'how far toward core the middle goes'),
	('Ramp', 'edge', 'number', 0.5, 0.0, 1.0, False, 'ramp: how hard the glow ramp dies off'),
	('Ramp', 'cut', 'number', 0.0, 0.0, 1.0, False, 'ramp: where the cut falls (0 follows liquidity)'),
	('Ramp', 'range', 'number', 0.0, 0.0, 1.0, False, 'ramp: how wide the cut is (0 follows viscosity)'),
	('Wobble', 'wobble', 'number', 0.0, 0.0, 0.3, False, 'how far the blob outer edge wobbles'),
	('Wobble', 'wobble-size', 'number', 0.3, 0.02, 2.0, False, 'the size of one ripple of the edge'),
	('Wobble', 'wobble-speed', 'number', 0.0, 0.0, 4.0, False, 'ripples a second (above 0 builds the wobble loop)'),
	('Wobble', 'wobble-frames', 'number', 10, 2, 40, True, 'pictures in one wobble loop'),
	('Float and cast', 'float', 'number', 0.0, 0.0, 0.3, False, 'how high the blob hovers and bobs over its shadow'),
	('Float and cast', 'float-period', 'number', 6.0, 1.0, 30.0, False, 'seconds for one bob'),
	('Float and cast', 'cast', 'number', 0.0, 0.0, 0.5, False, 'the goo own cast shadow depth'),
	('Float and cast', 'cast-softness', 'number', 0.08, 0.0, 0.5, False, 'the cast shadow blur'),
	('Float and cast', 'cast-strength', 'number', 1.0, 0.0, 3.0, False, 'how dark the cast shadow is'),
	('Float and cast', 'cast-color', 'colour', '', None, None, False, 'the cast shadow colour (empty: black)'),
	('Orbit', 'orbit', 'number', 0.0, 0.0, 2.0, False, 'on a colon, the size of the nodules that circle its dots'),
	('Orbit', 'orbit-top', 'number', 15.0, 0.0, 300.0, True, 'seconds for the top nodule to go round (0 or 2 to 300)'),
	('Orbit', 'orbit-bottom', 'number', 60.0, 0.0, 300.0, True, 'seconds for the bottom nodule to go round (0 or 2 to 300)'),
	('Orbit', 'orbit-radius', 'number', 0.0, 0.0, 6.0, False, 'how far the nodule centre is from its dot, in dot radii (0 auto)'),
)

LOOK_COLOUR_KEYS = frozenset({'color', 'colour', 'tint'})
#: Look settings whose choices the module's range columns leave as `None` (the docs list them).
LOOK_CHOICES = {'build': ('solid', 'twigs')}


def _look_of(part: dict):
	style = str(part.get('style', '')).strip().lower()
	if style in textlooks.LOOKS:
		return style
	if style in textlooks.ALIASES:
		return textlooks.ALIASES[style][0]
	return None


def _parts_of(spec) -> list:
	"""A picker spec (None, a mapping or a list) as a fresh list of part mappings."""
	if spec is None:
		return []
	if isinstance(spec, str):
		return [{'style': spec}]
	if isinstance(spec, dict):
		return [copy.deepcopy(spec)]
	return [copy.deepcopy(p) if isinstance(p, dict) else {'style': str(p)} for p in spec]


def catalogue():
	"""Every entry the picker offers: none, every style, every look, every alias, and the stacked cases."""
	items = [('none', None)]
	for style in STYLE_EFFECTS:
		items.append((style, {'style': style}))
	for look in textlooks.LOOKS:
		items.append((look, {'style': look}))
	for alias in textlooks.ALIASES:
		items.append((alias, {'style': alias}))
	items += [(label, spec) for label, spec in STACKED]
	return items


EFFECTS = catalogue()


def _effect_tip(label: str, spec) -> str:
	if spec is None:
		return 'plain letters, no text-effect'
	parts = _parts_of(spec)
	pieces = []
	for part in parts:
		style = str(part.get('style', ''))
		look = _look_of(part)
		if look is not None:
			overlay = bool(getattr(textlooks.load(look), 'overlay', False))
			pieces.append(f'{style} look ({"overlay on the letters" if overlay else "replaces the letters"})' if style == look else
			              f'{style}: alias of the {look} look{" (overlay)" if overlay else ""}')
		else:
			pieces.append(f'{style} style')
	if len(parts) > 1:
		return 'stacked: ' + ' + '.join(pieces)
	return pieces[0]


def listText() -> str:
	"""What `--list` prints: every effect entry, and the settings of every look with their defaults and ranges."""
	lines = [f'Effects ({len(EFFECTS)}):']
	for label, spec in EFFECTS:
		lines.append(f'  {label:<32} {_effect_tip(label, spec)}')
		for part in _parts_of(spec):
			look = _look_of(part)
			if look is None:
				continue
			module = textlooks.load(look)
			settings = []
			for key, setting in module.SETTINGS.items():
				default, low, high = setting[0], setting[1], setting[2]
				if isinstance(default, (int, float)) and not isinstance(default, bool) and isinstance(low, (int, float)) and isinstance(high, (int, float)):
					settings.append(f'{key}={default} [{low}..{high}]')
				else:
					settings.append(f'{key}={default!r}')
			if getattr(module, 'ORBIT', False):
				settings += ['orbit=0 [0..2]', 'orbit-top=15 [0, 2..300]', 'orbit-bottom=60 [0, 2..300]', 'orbit-radius=0 [0..6]']
			lines.append(f'      {look}: ' + ', '.join(settings))
	lines.append(f'\nLights: {", ".join(LIGHTS)}')
	lines.append(f'Grounds: {", ".join(GROUNDS)}')
	return '\n'.join(lines)


# Section: the ground


class Ground(QGraphicsItem):
	"""The preview's ground: a vertical gradient, plus the card, mock board and grid variations."""

	def __init__(self, rect: QRectF):
		super().__init__()
		self._rect = QRectF(rect)
		self.name = DEFAULT_GROUND
		self.setZValue(-100)
		self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		self.setAcceptHoverEvents(False)

	def boundingRect(self) -> QRectF:
		return self._rect

	def setName(self, name: str) -> None:
		if name in GROUNDS and name != self.name:
			self.name = name
			self.update()

	def set_name(self, name: str) -> None:
		self.setName(name)

	def paint(self, painter: QPainter, option, widget=None) -> None:
		r = self._rect
		painter.setPen(Qt.PenStyle.NoPen)
		if self.name == 'grid':
			painter.fillRect(r, QColor('#08090c'))
			pen = QPen(QColor(255, 255, 255, 28))
			pen.setWidthF(1.0)
			painter.setPen(pen)
			step = 24.0
			x = r.left() + step
			while x < r.right():
				painter.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
				x += step
			y = r.top() + step
			while y < r.bottom():
				painter.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
				y += step
			return
		a, b = GROUNDS.get(self.name, GROUNDS['night'])
		gradient = QLinearGradient(r.topLeft(), r.bottomLeft())
		gradient.setColorAt(0, QColor(a))
		gradient.setColorAt(1, QColor(b))
		painter.fillRect(r, gradient)
		if self.name == 'card':
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(QColor(255, 255, 255, 20))
			painter.drawRoundedRect(r.adjusted(16, 16, -16, -16), 18, 18)
		elif self.name == 'board':
			# A mock dashboard: a few dim cards and a horizon, so a look is seen on something board-like.
			painter.setBrush(QColor(255, 255, 255, 11))
			width = r.width()
			height = r.height()
			for x, y, w, h in ((r.left() + width * 0.04, r.top() + height * 0.12, width * 0.28, height * 0.34),
			                   (r.left() + width * 0.36, r.top() + height * 0.06, width * 0.58, height * 0.28),
			                   (r.left() + width * 0.04, r.top() + height * 0.56, width * 0.9, height * 0.32)):
				painter.drawRoundedRect(QRectF(x, y, w, h), 14, 14)
			painter.setBrush(QColor(255, 255, 255, 18))
			painter.drawRect(QRectF(r.left(), r.top() + height * 0.52, width, 2))
			painter.setBrush(QColor(255, 255, 255, 9))
			bar_y = r.top() + height * 0.73
			for i in range(5):
				painter.drawRoundedRect(QRectF(r.left() + width * (0.1 + i * 0.16), bar_y, width * 0.1, height * 0.08), 6, 6)


# Section: small controls


def _format_number(value: float, whole: bool, low: float, high: float) -> str:
	if whole:
		return str(int(round(value)))
	span = abs(high - low)
	digits = 3 if span <= 0.6 else 2
	return f'{value:.{digits}f}'


class ParamSlider(QWidget):
	"""A named slider over a float range. The default stays exact (not rounded to a slider step)."""

	changed = Signal(float)
	STEPS = 1000

	def __init__(self, label: str, low: float, high: float, value: float, whole: bool = False, tip: str = ''):
		super().__init__()
		self.default = float(value)
		self.whole = bool(whole)
		low, high = float(low), float(high)
		if high == low:
			high = low + 1.0
		self.low = min(low, self.default)
		self.high = max(high, self.default)
		if self.high == self.low:
			self.high = self.low + 1.0
		self.value = self.default
		row = QHBoxLayout(self)
		row.setContentsMargins(0, 0, 0, 0)
		row.setSpacing(6)
		self.nameLabel = QLabel(label)
		self.nameLabel.setFixedWidth(124)
		self.nameLabel.setToolTip(tip)
		self.slider = QSlider(Qt.Orientation.Horizontal)
		self.slider.setRange(0, self.STEPS)
		self.slider.setToolTip(tip)
		self.number = QLabel()
		self.number.setFixedWidth(54)
		self.number.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
		row.addWidget(self.nameLabel)
		row.addWidget(self.slider, 1)
		row.addWidget(self.number)
		self.setValue(self.default, emit=False)
		self.slider.valueChanged.connect(self._moved)

	def _position_value(self, position: int) -> float:
		value = self.low + (self.high - self.low) * position / self.STEPS
		return float(round(value)) if self.whole else float(value)

	def _moved(self, position: int) -> None:
		self.value = self._position_value(position)
		self._write()
		self.changed.emit(self.value)

	def _write(self) -> None:
		self.number.setText(_format_number(self.value, self.whole, self.low, self.high))

	def setValue(self, value, emit: bool = True) -> None:
		value = float(round(float(value))) if self.whole else float(value)
		self.slider.blockSignals(True)
		position = round((value - self.low) / (self.high - self.low) * self.STEPS)
		self.slider.setValue(max(0, min(self.STEPS, int(position))))
		self.slider.blockSignals(False)
		self.value = value
		self._write()
		if emit:
			self.changed.emit(self.value)

	set = setValue


class ChoiceControl(QWidget):
	"""A named combo box."""

	changed = Signal(str)

	def __init__(self, label: str, options, value: str, tip: str = ''):
		super().__init__()
		self.default = str(value)
		self.value = str(value)
		row = QHBoxLayout(self)
		row.setContentsMargins(0, 0, 0, 0)
		row.setSpacing(6)
		self.nameLabel = QLabel(label)
		self.nameLabel.setFixedWidth(124)
		self.nameLabel.setToolTip(tip)
		self.box = QComboBox()
		self.box.addItems([str(option) for option in options])
		if self.box.findText(self.value) >= 0:
			self.box.setCurrentText(self.value)
		self.box.setToolTip(tip)
		row.addWidget(self.nameLabel)
		row.addWidget(self.box, 1)
		self.box.currentTextChanged.connect(self._changed)

	def _changed(self, text: str) -> None:
		self.value = text
		self.changed.emit(text)

	def setValue(self, value, emit: bool = True) -> None:
		text = str(value)
		self.box.blockSignals(True)
		if self.box.findText(text) >= 0:
			self.box.setCurrentText(text)
		self.box.blockSignals(False)
		self.value = self.box.currentText()
		if emit:
			self.changed.emit(self.value)

	set = setValue


class LineControl(QWidget):
	"""A named line edit, with a picker and swatch for colours."""

	changed = Signal(str)

	def __init__(self, label: str, value: str, colour: bool = False, tip: str = ''):
		super().__init__()
		self.default = '' if value is None else str(value)
		self.value = self.default
		self.colour = bool(colour)
		row = QHBoxLayout(self)
		row.setContentsMargins(0, 0, 0, 0)
		row.setSpacing(6)
		self.nameLabel = QLabel(label)
		self.nameLabel.setFixedWidth(124)
		self.nameLabel.setToolTip(tip)
		self.edit = QLineEdit(self.value)
		self.edit.setToolTip(tip)
		row.addWidget(self.nameLabel)
		row.addWidget(self.edit, 1)
		self.swatch = None
		if self.colour:
			self.swatch = QLabel()
			self.swatch.setFixedSize(20, 18)
			pick = QPushButton('Pick…')
			pick.setFixedWidth(58)
			pick.clicked.connect(self._pick)
			row.addWidget(self.swatch)
			row.addWidget(pick)
			self._paint()
		self.edit.textChanged.connect(self._changed)

	def _paint(self) -> None:
		if self.swatch is None:
			return
		text = self.value.strip()
		colour = QColor(text) if text else QColor(Qt.GlobalColor.transparent)
		if colour.isValid() and text:
			self.swatch.setStyleSheet(f'background: {colour.name()}; border: 1px solid #888;')
		else:
			self.swatch.setStyleSheet('background: transparent; border: 1px solid #888;')

	def _changed(self, text: str) -> None:
		self.value = text
		if self.colour:
			self._paint()
		self.changed.emit(text)

	def _pick(self) -> None:
		start = QColor(self.value) if self.value and QColor(self.value).isValid() else QColor('#ffffff')
		colour = QColorDialog.getColor(start, self, 'Colour')
		if colour.isValid():
			self.edit.setText(colour.name())
			self.setValue(colour.name(), emit=True)

	def setInvalid(self, bad: bool) -> None:
		self.edit.setStyleSheet('border: 1px solid #c33;' if bad else '')

	def setValue(self, value, emit: bool = True) -> None:
		text = '' if value is None else str(value)
		self.edit.blockSignals(True)
		self.edit.setText(text)
		self.edit.blockSignals(False)
		self.value = text
		if self.colour:
			self._paint()
		if emit:
			self.changed.emit(text)

	set = setValue


# Section: the preview view


class PreviewView(QGraphicsView):
	"""The stage, fitted into the window."""

	def __init__(self):
		super().__init__()
		self.setBackgroundBrush(QColor('#080a0e'))
		self.setFrameShape(QFrame.Shape.NoFrame)
		self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing | QPainter.RenderHint.SmoothPixmapTransform)
		self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
		self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
		self.setDragMode(QGraphicsView.DragMode.NoDrag)
		self.setMinimumSize(420, 280)

	def resizeEvent(self, event):
		super().resizeEvent(event)
		self.fit()

	def fit(self) -> None:
		scene = self.scene()
		if scene is None:
			return
		self.fitInView(scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)


# Section: the playground window


class Playground(QWidget):
	"""Preview on the left, every effect and its controls on the right."""

	def __init__(self, stage=STAGE):
		super().__init__()
		self.setWindowTitle('Text playground — every text effect')
		self._closed = False
		self._stageSize = (int(stage[0]), int(stage[1]))
		self._effects = None
		self._parts: list = []
		self._paramControls: dict = {}
		self._paramGroups: list = []
		self._pausedTimers: list = []
		self._syncing = False
		self._measureStart = 0.0
		self._facingDefault = facinglib.configuredFacing

		self.textValue = DEFAULT_TEXT
		self.fontFamily = DEFAULT_FONT
		self.inkValue = DEFAULT_INK
		self.lightName = DEFAULT_LIGHT
		self.groundName = DEFAULT_GROUND
		self.playing = True
		self.still = False
		self.animFps = DEFAULT_FPS
		self.wghtValue = DEFAULT_AXES['wght']
		self.rondValue = DEFAULT_AXES['ROND']
		self.sizeValue = DEFAULT_SIZE

		self.view = PreviewView()
		self.scene = StudioScene(self.view)
		self.scene.setSceneRect(QRectF(0, 0, *self._stageSize))
		self.view.setScene(self.scene)

		self.ground = Ground(self.scene.sceneRect())
		self.scene.addItem(self.ground)

		self.stage = StudioStage(self.scene, DATA_PRESETS['Generic 0-100'])
		self.stage.setRect(self.scene.sceneRect())
		self.stage.resizeHandles.setVisible(False)
		self.stage.resizeHandles.setEnabled(False)
		with self.stage.action_pool:
			self.label = Label(parent=self.stage, geometry={'x': 0, 'y': 0, 'width': 1, 'height': 1, 'fillParent': True},
			                   text=DEFAULT_TEXT, font=DEFAULT_FONT, alignment='Center', color=DEFAULT_INK,
			                   margins=('6%', '6%', '6%', '6%'))
		self.label.textBox._effectAsync = False   # a still goo is built here and now, so its time is measured
		self._lockLabel()

		# Deterministic facing for shadows; restored on close.
		facinglib.configuredFacing = lambda config=None: 180.0

		self.paramTimer = QTimer(self, singleShot=True, interval=120, timeout=self._apply_effect)
		self.textTimer = QTimer(self, singleShot=True, interval=140, timeout=self._apply_text)
		self.fontTimer = QTimer(self, singleShot=True, interval=120, timeout=self._apply_font)
		self.inkTimer = QTimer(self, singleShot=True, interval=120, timeout=self._apply_ink)
		self.measureTimer = QTimer(self, interval=10, timeout=self._measure_tick)

		self._buildChrome()
		self._use_light(DEFAULT_LIGHT)
		self._set_font_now()
		self.label.textBox.value = DEFAULT_TEXT
		self.label.color = Color(DEFAULT_INK)
		self.selectEffect(DEFAULT_EFFECT)
		self._updateAnimControls()
		self._updateOutput()
		self.view.fit()

	# -- scene and chrome --

	def _lockLabel(self) -> None:
		flags = self.label.GraphicsItemFlag
		self.label.setFlag(flags.ItemIsMovable, False)
		self.label.setFlag(flags.ItemIsSelectable, False)
		self.label.setFlag(flags.ItemIsFocusable, False)
		self.label.setAcceptHoverEvents(False)
		self.label.resizeHandles.setEnabled(False)
		self.label.resizeHandles.setVisible(False)
		self.label.marginHandles.setEnabled(False)
		self.label.marginHandles.setVisible(False)

	def _buildChrome(self) -> None:
		outer = QHBoxLayout(self)
		outer.setContentsMargins(0, 0, 0, 0)
		split = QSplitter(Qt.Orientation.Horizontal)
		outer.addWidget(split)
		split.addWidget(self.view)

		side = QWidget()
		side.setMinimumWidth(470)
		side.setMaximumWidth(640)
		box = QVBoxLayout(side)
		box.setContentsMargins(8, 8, 8, 8)
		box.setSpacing(6)

		panel = QWidget()
		column = QVBoxLayout(panel)
		column.setContentsMargins(2, 2, 2, 2)
		column.setSpacing(5)

		def heading(text: str, parent=column):
			label = QLabel(f'<b>{text}</b>')
			label.setContentsMargins(0, 8, 0, 0)
			parent.addWidget(label)

		heading('Effect')
		self.effectBox = QComboBox()
		for index, (label, spec) in enumerate(EFFECTS):
			self.effectBox.addItem(label)
			self.effectBox.setItemData(index, _effect_tip(label, spec), Qt.ItemDataRole.ToolTipRole)
		self.effectBox.currentIndexChanged.connect(self._effectBoxChanged)
		column.addWidget(self.effectBox)

		heading('Text')
		self.textEdit = QLineEdit(DEFAULT_TEXT)
		self.textEdit.setToolTip('The label text; changing it re-renders through the real pipeline')
		self.textEdit.textEdited.connect(self._textEdited)
		column.addWidget(self.textEdit)

		self.fontBox = QComboBox()
		families = [DEFAULT_FONT] + sorted(f for f in QFontDatabase.families() if f and f != DEFAULT_FONT and not f.startswith('.'))
		self.fontBox.addItems(families)
		self.fontBox.setCurrentText(DEFAULT_FONT)
		self.fontBox.currentTextChanged.connect(self._fontEdited)
		row = QHBoxLayout()
		fontLabel = QLabel('font')
		fontLabel.setFixedWidth(124)
		row.addWidget(fontLabel)
		row.addWidget(self.fontBox, 1)
		column.addLayout(row)

		self.sizeSlider = ParamSlider('text height %', 25, 100, DEFAULT_SIZE, whole=True, tip='text-height: the text\'s share of the label box')
		self.sizeSlider.changed.connect(self._fontEdited)
		column.addWidget(self.sizeSlider)
		self.wghtSlider = ParamSlider('weight (wght)', 100, 900, DEFAULT_AXES['wght'], whole=True, tip='The font\'s weight axis')
		self.wghtSlider.changed.connect(self._fontEdited)
		column.addWidget(self.wghtSlider)
		self.rondSlider = ParamSlider('round (ROND)', 0, 100, DEFAULT_AXES['ROND'], whole=True, tip='Allo\'s roundness axis; ignored by fonts without ROND')
		self.rondSlider.changed.connect(self._fontEdited)
		column.addWidget(self.rondSlider)

		self.inkControl = LineControl('ink', DEFAULT_INK, colour=True, tip='The label ink: fill colour for the letters and the looks')
		self.inkControl.changed.connect(self._inkEdited)
		column.addWidget(self.inkControl)

		heading('Light and ground')
		self.lightBox = QComboBox()
		self.lightBox.addItems(list(LIGHTS))
		self.lightBox.setCurrentText(DEFAULT_LIGHT)
		self.lightBox.currentTextChanged.connect(self._lightChanged)
		line = QHBoxLayout()
		lightLabel = QLabel('light')
		lightLabel.setFixedWidth(124)
		line.addWidget(lightLabel)
		line.addWidget(self.lightBox, 1)
		column.addLayout(line)
		self.groundBox = QComboBox()
		self.groundBox.addItems(list(GROUNDS))
		self.groundBox.setCurrentText(DEFAULT_GROUND)
		self.groundBox.currentTextChanged.connect(self._groundChanged)
		line = QHBoxLayout()
		groundLabel = QLabel('ground')
		groundLabel.setFixedWidth(124)
		line.addWidget(groundLabel)
		line.addWidget(self.groundBox, 1)
		column.addLayout(line)

		heading('Parameters')
		self.paramsHost = QWidget()
		self.paramsLayout = QVBoxLayout(self.paramsHost)
		self.paramsLayout.setContentsMargins(0, 0, 0, 0)
		self.paramsLayout.setSpacing(6)
		column.addWidget(self.paramsHost)

		heading('Animation')
		animRow = QHBoxLayout()
		self.playButton = QPushButton('Pause')
		self.playButton.setToolTip('Play or pause the real animation timers (fireflies field, goo wobble/hover, colon orbit)')
		self.playButton.clicked.connect(self.togglePlay)
		animRow.addWidget(self.playButton)
		self.stillCheck = QCheckBox('Still (freeze at t=0)')
		self.stillCheck.toggled.connect(self._stillToggled)
		animRow.addWidget(self.stillCheck)
		animRow.addStretch(1)
		column.addLayout(animRow)
		self.timeSlider = ParamSlider('time (s)', 0.0, 10.0, 0.0, tip='Scrub the animation clock; moving it pauses playback')
		self.timeSlider.changed.connect(self._timeChanged)
		column.addWidget(self.timeSlider)
		self.fpsSlider = ParamSlider('fps', 4, 20, DEFAULT_FPS, whole=True, tip='The live ticker rate of the fireflies field')
		self.fpsSlider.changed.connect(self._fpsChanged)
		column.addWidget(self.fpsSlider)
		self.animInfo = QLabel('')
		self.animInfo.setWordWrap(True)
		self.animInfo.setStyleSheet('color: palette(mid);')
		column.addWidget(self.animInfo)

		heading('Output')
		self.renderLabel = QLabel('render: —')
		self.renderLabel.setWordWrap(True)
		column.addWidget(self.renderLabel)
		self.yamlView = QPlainTextEdit()
		self.yamlView.setReadOnly(True)
		self.yamlView.setMaximumHeight(150)
		self.yamlView.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
		column.addWidget(self.yamlView)
		buttonRow = QHBoxLayout()
		copy = QPushButton('Copy settings')
		copy.setToolTip('Copy a paste-able text-effect YAML block (with text, font and colour) for a dashboard')
		copy.clicked.connect(self.copySettings)
		buttonRow.addWidget(copy)
		reset = QPushButton('Reset')
		reset.clicked.connect(self.reset)
		buttonRow.addWidget(reset)
		buttonRow.addStretch(1)
		column.addLayout(buttonRow)
		self.status = QLabel('')
		self.status.setWordWrap(True)
		column.addWidget(self.status)
		column.addStretch(1)

		scroll = QScrollArea()
		scroll.setWidget(panel)
		scroll.setWidgetResizable(True)
		scroll.setFrameShape(QFrame.Shape.NoFrame)
		scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
		self.panel = scroll
		split.addWidget(scroll)
		split.setStretchFactor(0, 1)
		split.setStretchFactor(1, 0)
		split.setSizes([900, 520])

	# -- effect selection and parameters --

	def effectLabels(self) -> list:
		return [label for label, _ in EFFECTS]

	def effectIndex(self, name) -> int:
		if isinstance(name, int):
			return name
		text = str(name).strip()
		for index, (label, _) in enumerate(EFFECTS):
			if label == text:
				return index
		lowered = text.lower()
		for index, (label, _) in enumerate(EFFECTS):
			if label.lower() == lowered:
				return index
		for index, (label, _) in enumerate(EFFECTS):
			if label.lower().startswith(lowered):
				return index
		raise KeyError(f'no effect called {name!r}; try --list')

	def selectEffect(self, name, apply: bool = True):
		index = self.effectIndex(name)
		self._syncing = True
		self.effectBox.setCurrentIndex(index)
		self._syncing = False
		self._loadEffect(index, apply=apply)

	def _effectBoxChanged(self, index: int) -> None:
		if self._syncing or self._closed:
			return
		self._loadEffect(index)

	def _loadEffect(self, index: int, apply: bool = True) -> None:
		_, spec = EFFECTS[index]
		self._parts = _parts_of(spec)
		self._rebuildParams()
		self._updateOutput()
		if apply:
			self._renderOperation(self._applyEffectNow)

	def _rebuildParams(self) -> None:
		while self.paramsLayout.count():
			item = self.paramsLayout.takeAt(0)
			widget = item.widget()
			if widget is not None:
				widget.deleteLater()
		self._paramControls = {}
		self._paramGroups = []
		for index, part in enumerate(self._parts):
			style = str(part.get('style', 'none'))
			title = f'{index + 1}. {style}' if len(self._parts) > 1 else style
			group = QGroupBox(title)
			layout = QVBoxLayout(group)
			layout.setContentsMargins(8, 6, 8, 8)
			layout.setSpacing(4)
			controls: dict = {}
			look = _look_of(part)
			if look is not None:
				self._buildLookControls(layout, index, part, look, controls)
			elif style in text_effect.STYLES and style != 'none':
				self._buildStyleControls(layout, index, part, style, controls)
			self.paramsLayout.addWidget(group)
			self._paramControls[index] = controls
			self._paramGroups.append(group)
		self.paramsLayout.addStretch(1)

	def _wire(self, layout: QVBoxLayout, controls: dict, index: int, key: str, control) -> None:
		controls[key] = control
		control.changed.connect(lambda value, i=index, k=key: self._paramChanged(i, k, value))
		layout.addWidget(control)

	def _buildLookControls(self, layout: QVBoxLayout, index: int, part: dict, look: str, controls: dict) -> None:
		module = textlooks.load(look)
		light = ChoiceControl('light', ('default', 'sun', 'top', 'top-left', 'top-right'), part.get('light') or 'default',
		                      'Where the light comes from (default follows the sun)')
		light.default = 'default'
		self._wire(layout, controls, index, 'light', light)
		for key, setting in module.SETTINGS.items():
			default, low, high = setting[0], setting[1], setting[2]
			help_text = setting[3] if len(setting) > 3 else ''
			if key == 'style' and look == 'fireflies':
				current = part.get('style') if part.get('style') in ('firefly', 'fairy') else str(default)
				control = ChoiceControl('style', ('firefly', 'fairy'), str(current), help_text)
				control.default = str(default)
				self._wire(layout, controls, index, key, control)
				continue
			if isinstance(default, (int, float)) and not isinstance(default, bool):
				lo = low if isinstance(low, (int, float)) and not isinstance(low, bool) else default - 1
				hi = high if isinstance(high, (int, float)) and not isinstance(high, bool) else default + 1
				current = part.get(key, default)
				whole = isinstance(default, int) and not isinstance(default, bool)
				control = ParamSlider(key, lo, hi, current, whole=whole, tip=help_text)
				control.default = float(default)
			elif isinstance(default, str) and (
					(isinstance(low, str) and isinstance(high, str) and low and high and low != high) or key in LOOK_CHOICES):
				options = (low, high) if isinstance(low, str) and isinstance(high, str) and low and high and low != high else LOOK_CHOICES[key]
				current = part.get(key, default)
				control = ChoiceControl(key, options, str(current), help_text)
				control.default = str(default)
			else:
				default_text = '' if default is None else str(default)
				colour = key in LOOK_COLOUR_KEYS or default_text.startswith('#')
				current = str(part.get(key, default_text))
				control = LineControl(key, current, colour=colour, tip=help_text)
				control.default = default_text
			self._wire(layout, controls, index, key, control)
		if getattr(module, 'ORBIT', False):
			for key, default, lo, hi, whole in ORBIT_FIELDS:
				current = part.get(key, default)
				control = ParamSlider(key, lo, hi, current, whole=whole, tip='A clock colon\'s orbiting nodule on this look')
				control.default = float(default)
				self._wire(layout, controls, index, key, control)

	def _buildStyleControls(self, layout: QVBoxLayout, index: int, part: dict, style: str, controls: dict) -> None:
		light = ChoiceControl('light', ('default', 'sun', 'top', 'top-left', 'top-right'), part.get('light') or 'default',
		                      'Where the light comes from (a shadow follows the sun unless told otherwise)')
		light.default = 'default'
		self._wire(layout, controls, index, 'light', light)
		depth_default = text_effect.DEFAULT_DEPTH.get(style, 0.0)
		depth = ParamSlider('depth', 0.0, 0.5, part.get('depth', depth_default), tip='How far the effect reaches, a share of the text height')
		depth.default = float(depth_default)
		self._wire(layout, controls, index, 'depth', depth)
		if style == 'shadow':
			soft = ParamSlider('softness', 0.0, 0.5, part.get('softness', text_effect.DEFAULT_SOFTNESS), tip='How blurred the shadow is')
			soft.default = float(text_effect.DEFAULT_SOFTNESS)
			self._wire(layout, controls, index, 'softness', soft)
		if style == 'bevel':
			spread = ParamSlider('spread', 0.0, 0.5, part.get('spread', 0.0), tip='Bevel only: how large and soft its shading is')
			spread.default = 0.0
			self._wire(layout, controls, index, 'spread', spread)
		strength = ParamSlider('strength', 0.0, 3.0, part.get('strength', 1.0), tip='How visible: 1 normal, past 1 overdriven')
		strength.default = 1.0
		self._wire(layout, controls, index, 'strength', strength)
		colour = LineControl('color', str(part.get('color') or ''), colour=True, tip='Shadow, dark side or extruded side colour (empty: black or darker ink)')
		colour.default = ''
		self._wire(layout, controls, index, 'color', colour)
		if style != 'goo':
			return
		section = None
		for row in GOO_KEYS:
			group, key, kind, default, low, high, whole, tip = row
			if group != section:
				title = QLabel(f'<b>{group}</b>')
				title.setContentsMargins(0, 6, 0, 0)
				layout.addWidget(title)
				section = group
			if kind == 'number':
				control = ParamSlider(key, low, high, part.get(key, default), whole=whole, tip=tip)
				control.default = float(default)
			elif kind == 'choice':
				control = ChoiceControl(key, low, str(part.get(key, default)), tip)
				control.default = str(default)
			else:
				control = LineControl(key, str(part.get(key) or ''), colour=True, tip=tip)
				control.default = ''
			self._wire(layout, controls, index, key, control)

	def _paramChanged(self, index: int, key: str, value) -> None:
		if index >= len(self._parts):
			return
		part = self._parts[index]
		control = self._paramControls.get(index, {}).get(key)
		default = getattr(control, 'default', None)
		if key == 'style' and _look_of(part) == 'fireflies':
			part['style'] = str(value)
		else:
			if isinstance(value, str) and control is not None and getattr(control, 'colour', False):
				if value and not QColor(value).isValid():
					control.setInvalid(True)
					self._setStatus(f'{key}: not a colour: {value!r}')
					return
				control.setInvalid(False)
			if key in ('orbit-top', 'orbit-bottom') and isinstance(value, (int, float)) and 0 < value < 2:
				value = 0.0
				control.setValue(value, emit=False)
			self._store(part, key, value, default)
		self._updateOutput()
		self.paramTimer.start()

	def _store(self, part: dict, key: str, value, default) -> None:
		"""Keeps only what differs from the default in the part's spec (so the YAML stays short)."""
		if isinstance(default, (int, float)) and not isinstance(default, bool):
			same = isinstance(value, (int, float)) and abs(float(value) - float(default)) < 1e-9
		else:
			same = value is None or str(value) == str(default) or value == ''
		if same:
			part.pop(key, None)
		else:
			part[key] = value

	def setParam(self, key: str, value, part: int = 0) -> None:
		"""Sets a parameter control from code (a test or a script); emits as a person moving it would."""
		control = self._paramControls[part][key]
		control.setValue(value, emit=True)

	def paramValue(self, key: str, part: int = 0):
		return self._paramControls[part][key].value

	# -- applying the effect --

	def _effectsFromParts(self):
		if not self._parts:
			return None
		spec = self._parts[0] if len(self._parts) == 1 else self._parts
		return text_effect.parseAll(copy.deepcopy(spec)) or None

	def _apply_effect(self) -> None:
		if self._closed or self.label is None:
			return
		self._renderOperation(self._applyEffectNow)

	def _applyEffectNow(self) -> bool:
		try:
			effects = self._effectsFromParts()
		except ValueError as error:
			self._setStatus(f'error: {error}')
			return False
		self._effects = effects
		self.label.textEffect = effects
		self._updateOutput()
		return True

	def _renderOperation(self, operation) -> None:
		start = time.perf_counter()
		try:
			ok = operation()
		except Exception as error:  # noqa: BLE001 - a control mid-edit must not take the window down
			self._setStatus(f'{type(error).__name__}: {error}')
			return
		if ok is False:
			return
		self._updateOutput()
		if any(effect.isLook for effect in (self._effects or ())):
			self._measureStart = start
			self.measureTimer.start()
			self._setStatus('rendering…')
		else:
			self.measureTimer.stop()
			self._finishRender(start)

	def _measure_tick(self) -> None:
		if self._closed:
			self.measureTimer.stop()
			return
		try:
			busy = lookpicture.busy()
		except Exception:  # noqa: BLE001
			busy = False
		if busy:
			if time.perf_counter() - self._measureStart > 90.0:
				self.measureTimer.stop()
				self._setStatus('render timed out')
			return
		self.measureTimer.stop()
		self._finishRender(self._measureStart)

	def _finishRender(self, start: float) -> None:
		elapsed = (time.perf_counter() - start) * 1000.0
		gpu = self.gpuLabel()
		self.renderLabel.setText(f'render: {elapsed:.0f} ms · {gpu}')
		self._setStatus('ready')
		self._refreshLabelCache()
		self._updateAnimInfo()
		self._applyAnimFps()

	def _refreshLabelCache(self) -> None:
		"""Drop the text item's device pixmap after an ink change: a cached path item can keep the old colour."""
		try:
			if self.label is None:
				return
			box = self.label.textBox
			from PySide6.QtWidgets import QGraphicsItem
			mode = box.cacheMode()
			box.setCacheMode(QGraphicsItem.CacheMode.NoCache)
			box.setCacheMode(mode)
			box.update()
			self.label.update()
		except Exception:  # noqa: BLE001 - the window may be closing
			pass

	def gpuLabel(self) -> str:
		effects = self._effects or ()
		looks = [effect for effect in effects if effect.isLook]
		if not looks:
			return 'CPU (vector)' if effects else 'CPU'
		states = []
		for style in dict.fromkeys(effect.style for effect in looks):
			module = textlooks.load(style)
			if not hasattr(module, 'render_gpu'):
				states.append('CPU')
			elif lookgpu.available() and style not in lookpicture._gpuFailed:
				states.append('GPU')
			elif style in lookpicture._gpuFailed:
				states.append('CPU (GPU fallback)')
			else:
				states.append('CPU')
		if all(state == 'GPU' for state in states):
			return 'GPU (wgpu)'
		if 'GPU' in states:
			return 'GPU + CPU'
		if any('fallback' in state for state in states):
			return 'CPU (GPU fallback)'
		return 'CPU'

	# -- text, font, ink, light, ground --

	def _textEdited(self, text: str) -> None:
		if self._syncing:
			return
		self.textValue = text
		self._updateOutput()
		self.textTimer.start()

	def set_text(self, text: str) -> None:
		self.textValue = str(text)
		self._syncing = True
		self.textEdit.setText(self.textValue)
		self._syncing = False
		self._updateOutput()
		self.textTimer.start(0)

	def _apply_text(self) -> None:
		if self._closed or self.label is None:
			return

		def change():
			if str(self.label.textBox.value) != self.textValue:
				self.label.textBox.value = self.textValue
			return True

		self._renderOperation(change)

	def _fontEdited(self, *_args) -> None:
		if self._syncing:
			return
		self.fontFamily = self.fontBox.currentText()
		self.wghtValue = int(round(self.wghtSlider.value))
		self.rondValue = int(round(self.rondSlider.value))
		self.sizeValue = int(round(self.sizeSlider.value))
		self.rondSlider.setEnabled(self.fontFamily == DEFAULT_FONT)
		self._updateOutput()
		self.fontTimer.start()

	def _set_font_now(self):
		family = self.fontFamily
		if self.label.fontFamily != family:
			self.label.fontFamily = family
		spec = {'wght': int(round(self.wghtValue))}
		if family == DEFAULT_FONT:
			spec['ROND'] = int(round(self.rondValue))
		spec['fallback'] = dict(spec)
		self.label.fontAxes = FontAxes(spec)
		self.label.textHeight = f'{int(round(self.sizeValue))}%'
		return True

	def _apply_font(self) -> None:
		if self._closed or self.label is None:
			return
		self._renderOperation(self._set_font_now)

	def set_font(self, family: str = None, wght: int = None, rond: int = None, size: int = None) -> None:
		self._syncing = True
		if family is not None:
			self.fontBox.setCurrentText(family)
			self.fontFamily = family
		if wght is not None:
			self.wghtSlider.setValue(wght, emit=False)
			self.wghtValue = int(wght)
		if rond is not None:
			self.rondSlider.setValue(rond, emit=False)
			self.rondValue = int(rond)
		if size is not None:
			self.sizeSlider.setValue(size, emit=False)
			self.sizeValue = int(size)
		self._syncing = False
		self.rondSlider.setEnabled(self.fontFamily == DEFAULT_FONT)
		self._updateOutput()
		self.fontTimer.start(0)

	def _inkEdited(self, text: str) -> None:
		value = str(text).strip()
		if value and not QColor(value).isValid():
			self.inkControl.setInvalid(True)
			return
		self.inkControl.setInvalid(False)
		self.inkValue = value or DEFAULT_INK
		self._updateOutput()
		self.inkTimer.start()

	def set_ink(self, value: str) -> None:
		self.inkControl.setValue(value, emit=False)
		self.inkValue = value
		self.inkControl.setInvalid(False)
		self._updateOutput()
		self.inkTimer.start(0)

	def _apply_ink(self) -> None:
		if self._closed or self.label is None:
			return
		value = self.inkValue or DEFAULT_INK
		if not QColor(value).isValid():
			self._setStatus(f'ink: not a colour: {value!r}')
			return
		self._renderOperation(lambda: (setattr(self.label, 'color', Color(value)), True)[1])
		QTimer.singleShot(0, self._refreshLabelCache)

	def _use_light(self, name: str) -> None:
		light, sky = LIGHTS[name]
		lightlib.override(light)
		lightlib.setSky(direct=sky.get('direct'), diffuse=sky.get('diffuse'), cover=sky.get('cover'))

	def _lightChanged(self, name: str) -> None:
		if self._syncing:
			return
		self.set_light(name)

	def set_light(self, name: str) -> None:
		if name not in LIGHTS:
			raise KeyError(f'no light called {name!r}; choose from {", ".join(LIGHTS)}')
		self.lightName = name
		self._syncing = True
		self.lightBox.setCurrentText(name)
		self._syncing = False
		self._use_light(name)
		self._renderOperation(self._applyEffectNow)

	def _groundChanged(self, name: str) -> None:
		if self._syncing:
			return
		self.set_ground(name)

	def set_ground(self, name: str) -> None:
		if name not in GROUNDS:
			raise KeyError(f'no ground called {name!r}; choose from {", ".join(GROUNDS)}')
		self.groundName = name
		self._syncing = True
		self.groundBox.setCurrentText(name)
		self._syncing = False
		self.ground.setName(name)
		self._updateOutput()

	# -- animation --

	def _effectLayers(self) -> list:
		try:
			return list(self.label.textBox._effectLayers)
		except Exception:  # noqa: BLE001
			return []

	def _liveFields(self) -> list:
		return [field for field in list(fireflies._fields) if isinstance(field, fireflies.FireflyField) and isValid(field) and field.scene() is not None]

	def _allFields(self) -> list:
		return [field for field in list(fireflies._fields) if isinstance(field, fireflies.FireflyField) and isValid(field)]

	def pauseAnimation(self) -> None:
		self._pausedTimers = []
		if fireflies._timer is not None and isValid(fireflies._timer) and fireflies._timer.isActive():
			fireflies._timer.stop()
		if fx._wobbleTimer is not None and isValid(fx._wobbleTimer) and fx._wobbleTimer.isActive():
			fx._wobbleTimer.stop()
		for layer in self._effectLayers():
			for attribute in ('_orbit', '_lookOrbit'):
				state = layer.__dict__.get(attribute)
				timer = getattr(state, 'timer', None) if state is not None else None
				if timer is not None and isValid(timer) and timer.isActive():
					timer.stop()
					self._pausedTimers.append(timer)

	def resumeAnimation(self) -> None:
		if fireflies._timer is not None and isValid(fireflies._timer) and self._liveFields():
			fireflies._ensureTimer()
		if fx._wobbleTimer is not None and isValid(fx._wobbleTimer) and list(fx._wobblers):
			fx._wobbleTimer.start()
		for timer in self._pausedTimers:
			if isValid(timer):
				timer.start()
		self._pausedTimers = []

	def setPlaying(self, on: bool) -> None:
		on = bool(on)
		self.playing = on
		if self._closed:
			self._updateAnimControls()
			return
		if on:
			self.resumeAnimation()
			if self.still:
				self.still = False
		else:
			self.pauseAnimation()
		self._updateAnimControls()
		self._updateAnimInfo()

	def togglePlay(self) -> None:
		self.setPlaying(not self.playing)

	def _stillToggled(self, on: bool) -> None:
		if self._syncing:
			return
		self.still = bool(on)
		if self.still:
			self.setPlaying(False)
			self.timeSlider.setValue(0, emit=False)
			self._scrub(0.0)
		else:
			self.setPlaying(True)

	def _timeChanged(self, value: float) -> None:
		if self._syncing:
			return
		self._scrub(float(value))

	def _fpsChanged(self, value: float) -> None:
		if self._syncing:
			return
		self.animFps = max(4.0, min(20.0, float(round(value))))
		self._applyAnimFps()
		self._updateAnimInfo()

	def _scrub(self, t: float) -> None:
		if self.playing and not self._closed:
			self.setPlaying(False)
		for field in self._liveFields():
			try:
				field.tick(field._t0 + float(t))
			except RuntimeError:
				pass
		for layer in list(fx._wobblers):
			try:
				layer.tickWobble(float(t))
			except RuntimeError:
				pass
		for layer in self._effectLayers():
			state = layer.__dict__.get('_lookOrbit')
			if state is not None:
				try:
					state.tick(now=float(t))
				except Exception:  # noqa: BLE001 - the orbit may still be baking
					pass
		self.view.viewport().update()

	def _applyAnimFps(self) -> None:
		fps = max(4.0, min(20.0, float(self.animFps)))
		if fireflies._timer is not None and isValid(fireflies._timer):
			fireflies._timer.setInterval(max(50, int(math.ceil(1000.0 / fps))))
		for field in self._allFields():
			field._fps = fps
			field._next = 0.0

	def _updateAnimControls(self) -> None:
		self._syncing = True
		self.playButton.setText('Pause' if self.playing else 'Play')
		self.stillCheck.setChecked(bool(self.still))
		self._syncing = False

	def _animationLabel(self) -> str:
		effects = self._effects or ()
		pieces = []
		fields = self._allFields()
		if fields:
			dots = sum(len(field._dots) for field in fields)
			styles = sorted({getattr(field, '_style', 'firefly') for field in fields})
			pieces.append(f'fireflies field ({dots} dots, {" / ".join(styles)}, {self.animFps:.0f} fps)')
		for effect in effects:
			if effect.style == 'goo':
				if effect.wobble and effect.wobbleSpeed:
					pieces.append('goo wobble frames')
				if effect.hover > 0:
					pieces.append('goo hover')
				if effect.orbit > 0:
					pieces.append('goo colon orbit')
			elif effect.orbit > 0 and (effect.isLook or effect.style == 'cloud'):
				pieces.append('colon orbit')
		if pieces:
			return 'animated: ' + ', '.join(dict.fromkeys(pieces))
		if any(effect.isLook for effect in effects):
			return 'still picture: the board draws a look as one picture (only fireflies, goo wobble/orbit animate)'
		if effects:
			return 'still: vector effects do not animate'
		return 'plain text'

	def _updateAnimInfo(self) -> None:
		if hasattr(self, 'animInfo'):
			self.animInfo.setText(self._animationLabel())

	# -- output --

	def settingsDict(self) -> dict:
		data = {'text': self.textValue}
		if self.fontFamily != DEFAULT_FONT:
			data['font'] = self.fontFamily
		axes = {}
		if int(round(self.wghtValue)) != DEFAULT_AXES['wght']:
			axes['wght'] = int(round(self.wghtValue))
		if self.fontFamily == DEFAULT_FONT and int(round(self.rondValue)) != DEFAULT_AXES['ROND']:
			axes['ROND'] = int(round(self.rondValue))
		if axes:
			axes['fallback'] = dict(axes)
			data['font-axes'] = axes
		if self.inkValue.lower() != DEFAULT_INK:
			data['color'] = self.inkValue
		effects = self._effects
		if not self._parts:
			effects = None
		else:
			try:
				effects = self._effectsFromParts()
			except ValueError:
				pass
		if not effects:
			data['text-effect'] = 'none'
		else:
			encoded = [effect.encode() for effect in effects]
			data['text-effect'] = encoded[0] if len(encoded) == 1 else encoded
		return data

	def settingsYaml(self) -> str:
		body = yaml.safe_dump(self.settingsDict(), sort_keys=False, allow_unicode=True, default_flow_style=False)
		header = (f'# Text playground settings (devtools/text_playground.py)\n'
		          f'# preview: text-height={int(round(self.sizeValue))}% · light={self.lightName} · ground={self.groundName}\n')
		return header + body

	def _updateOutput(self) -> None:
		if self._closed or not hasattr(self, 'yamlView'):
			return
		try:
			text = self.settingsYaml()
		except Exception as error:  # noqa: BLE001 - a control mid-edit must not take the window down
			text = f'{type(error).__name__}: {error}'
		if self.yamlView.toPlainText() != text:
			self.yamlView.setPlainText(text)

	def copySettings(self) -> str:
		text = self.settingsYaml()
		QApplication.clipboard().setText(text)
		self._setStatus('copied settings YAML to the clipboard')
		return text

	def reset(self) -> None:
		for timer in (self.paramTimer, self.textTimer, self.fontTimer, self.inkTimer, self.measureTimer):
			timer.stop()
		self._syncing = True
		self.textValue = DEFAULT_TEXT
		self.fontFamily = DEFAULT_FONT
		self.wghtValue = DEFAULT_AXES['wght']
		self.rondValue = DEFAULT_AXES['ROND']
		self.sizeValue = DEFAULT_SIZE
		self.inkValue = DEFAULT_INK
		self.lightName = DEFAULT_LIGHT
		self.groundName = DEFAULT_GROUND
		self.animFps = DEFAULT_FPS
		self.textEdit.setText(DEFAULT_TEXT)
		self.fontBox.setCurrentText(DEFAULT_FONT)
		self.sizeSlider.setValue(DEFAULT_SIZE, emit=False)
		self.wghtSlider.setValue(DEFAULT_AXES['wght'], emit=False)
		self.rondSlider.setValue(DEFAULT_AXES['ROND'], emit=False)
		self.rondSlider.setEnabled(True)
		self.inkControl.setValue(DEFAULT_INK, emit=False)
		self.inkControl.setInvalid(False)
		self.lightBox.setCurrentText(DEFAULT_LIGHT)
		self.groundBox.setCurrentText(DEFAULT_GROUND)
		self.timeSlider.setValue(0.0, emit=False)
		self.fpsSlider.setValue(DEFAULT_FPS, emit=False)
		self.still = False
		self._syncing = False
		self._use_light(DEFAULT_LIGHT)
		self.ground.setName(DEFAULT_GROUND)
		self.label.color = Color(DEFAULT_INK)
		self._set_font_now()
		self.label.textBox.value = DEFAULT_TEXT
		self.setPlaying(True)
		self._updateAnimControls()
		self.selectEffect(DEFAULT_EFFECT)
		self._updateAnimInfo()
		self._updateOutput()

	# -- preview and settling --

	def previewImage(self, scale: float = 1.6) -> QImage:
		"""The stage (ground, label and effects) as an image, at `scale` times its scene size."""
		self.scene.update()
		QApplication.processEvents()
		rect = self.scene.sceneRect()
		size = QSize(max(1, round(rect.width() * scale)), max(1, round(rect.height() * scale)))
		image = QImage(size, QImage.Format.Format_ARGB32)
		image.fill(QColor('#000000'))
		painter = QPainter(image)
		painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing | QPainter.RenderHint.SmoothPixmapTransform)
		self.scene.render(painter, QRectF(image.rect()), rect)
		painter.end()
		return image

	def hasVisibleEffect(self) -> bool:
		"""True when the label draws something over the bare ground (plain letters or an effect/look)."""
		full = self.previewImage(1.0)
		self.label.setVisible(False)
		QApplication.processEvents()
		bare = self.previewImage(1.0)
		self.label.setVisible(True)
		QApplication.processEvents()
		width, height = full.width(), full.height()
		step_x = max(1, width // 96)
		step_y = max(1, height // 64)
		diffs = total = 0
		for y in range(0, height, step_y):
			for x in range(0, width, step_x):
				total += 1
				if full.pixel(x, y) != bare.pixel(x, y):
					diffs += 1
		return total > 0 and diffs / total > 0.002

	def shot(self, path: str) -> bool:
		image = self.previewImage(2.0)
		return bool(image.save(path, 'PNG'))

	def settle(self, timeout: float = 90.0, extra: float = 0.08) -> bool:
		"""Run the event loop until the debounce, the look worker and any frame build are quiet."""
		end = time.monotonic() + timeout
		quiet = None
		while time.monotonic() < end:
			QApplication.processEvents()
			busy = any(timer.isActive() for timer in (self.paramTimer, self.textTimer, self.fontTimer, self.inkTimer, self.measureTimer))
			try:
				busy = busy or lookpicture.busy()
			except Exception:  # noqa: BLE001
				pass
			if not busy:
				quiet = quiet or time.monotonic()
				if time.monotonic() - quiet >= extra:
					QApplication.processEvents()
					return True
			else:
				quiet = None
			time.sleep(0.005)
		return False

	def _setStatus(self, message: str) -> None:
		if hasattr(self, 'status'):
			self.status.setText(message)

	# -- life --

	def closeEvent(self, event):
		self.shutdown()
		super().closeEvent(event)

	def shutdown(self) -> None:
		if self._closed:
			return
		self._closed = True
		for timer in (self.paramTimer, self.textTimer, self.fontTimer, self.inkTimer, self.measureTimer):
			timer.stop()
		self.playing = True
		try:
			self.resumeAnimation()
		except Exception:  # noqa: BLE001
			pass
		try:
			if self.label is not None:
				self.label.textEffect = None
		except Exception:  # noqa: BLE001
			pass
		self._effects = None
		facinglib.configuredFacing = self._facingDefault
		lightlib.override(None)
		lightlib.setSky(direct=None, diffuse=None, cover=None)


# Section: command line and self-test


def selftest(window: Playground) -> tuple[list, int]:
	"""Selects every effect, checks it renders and round-trips; drives the animation controls once."""
	failures = []
	checked = 0
	app = QApplication.instance()

	def fail(message: str) -> None:
		failures.append(message)

	for label, _ in EFFECTS:
		try:
			window.selectEffect(label)
			if not window.settle(120.0):
				fail(f'{label}: did not settle')
				continue
			if not window.hasVisibleEffect():
				fail(f'{label}: rendered nothing visible')
				continue
			data = yaml.safe_load(window.settingsYaml())
			parsed = text_effect.parseAll(data.get('text-effect'))
			current = tuple(window.label.textEffect or ())
			if parsed != current:
				fail(f'{label}: settings YAML does not round-trip ({parsed!r} != {current!r})')
				continue
			checked += 1
		except Exception as error:  # noqa: BLE001
			fail(f'{label}: {type(error).__name__}: {error}')

	# The animation controls: the fireflies overlay should have a field, and pause/play should stop/start its timer.
	try:
		stacked = 'moss + fairy (count 8)'
		window.selectEffect(stacked)
		if not window.settle(120.0):
			fail(f'{stacked}: did not settle before the animation check')
		else:
			fields = window._liveFields()
			if not fields:
				fail(f'{stacked}: no fireflies field was created')
			else:
				window.setPlaying(False)
				timer = fireflies._timer
				if timer is not None and timer.isActive():
					fail('Pause left the fireflies timer running')
				window.setPlaying(True)
				if timer is not None and not timer.isActive():
					fail('Play did not restart the fireflies timer')
				window.timeSlider.setValue(1.0, emit=True)
				app.processEvents()
				window.setPlaying(True)
	except Exception as error:  # noqa: BLE001
		fail(f'animation controls: {type(error).__name__}: {error}')

	return failures, checked


def main(argv=None) -> int:
	parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	parser.add_argument('--list', action='store_true', help='list every effect and its settings, then quit')
	parser.add_argument('--shot', metavar='OUT.png', help='render the current default effect to a PNG, then quit')
	parser.add_argument('--selftest', action='store_true', help='cycle every effect offscreen and quit')
	parser.add_argument('--effect', help='an effect label to select (see --list)')
	parser.add_argument('--text', help='the sample text (default 72°)')
	parser.add_argument('--light', choices=tuple(LIGHTS), help='preview light')
	parser.add_argument('--ground', choices=tuple(GROUNDS), help='preview ground')
	if argv is None and _PROGRAM_ARGV is not None:
		argv = _PROGRAM_ARGV
	args = parser.parse_args(argv)

	if args.list:
		print(listText())
		return 0

	headless = bool(args.selftest or args.shot)
	from LevityDash.devtools import _nofront
	if headless:
		_nofront.accessory()   # right after the QApplication the LevityDash import built: no Dock, no focus
	app = QApplication.instance() or QApplication(sys.argv[:1])
	window = Playground()
	window.resize(1400, 880)
	if args.effect:
		try:
			window.selectEffect(args.effect)
		except KeyError as error:
			parser.error(str(error))
	if args.text is not None:
		window.set_text(args.text)
	if args.light:
		window.set_light(args.light)
	if args.ground:
		window.set_ground(args.ground)
	if headless:
		window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
		_nofront.quiet(window)
	window.show()

	try:
		if args.selftest:
			failures, checked = selftest(window)
			if failures:
				for line in failures:
					print(line, file=sys.stderr)
				print(f'selftest FAILED: {checked}/{len(EFFECTS)} effects ok, {len(failures)} failures')
				return 1
			print(f'selftest OK: {checked}/{len(EFFECTS)} effects rendered and round-tripped; animation controls ok')
			return 0
		if args.shot:
			if not window.settle(120.0):
				print('timed out waiting for the render', file=sys.stderr)
				return 1
			if not window.shot(args.shot):
				print(f'could not write {args.shot}', file=sys.stderr)
				return 1
			print(f'{window.renderLabel.text()} -> {args.shot}')
			return 0
		signal.signal(signal.SIGINT, lambda *_: app.quit())
		signal.signal(signal.SIGTERM, lambda *_: app.quit())
		wake = QTimer()
		wake.start(200)
		wake.timeout.connect(lambda: None)
		return app.exec()
	finally:
		window.shutdown()
		window.close()


if __name__ == '__main__':
	raise SystemExit(main())
