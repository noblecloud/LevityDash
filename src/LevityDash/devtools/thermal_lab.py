#!/usr/bin/env python
"""Dev-only: the thermal goo lab - slide a temperature through a temperature reading and tweak every temperature-reactive knob.

The thermal goo (`lib/ui/thermal.py`, opt-in `thermal: {temperature: 31, ...}` on a `goo` text effect) turns the goo to
lava-lamp wax when it is hot and to cut ice when it is cold, and leaves it alone across your comfort band. Each glyph carries
a colour gradient (lava or ice palette, clamped), the font's ROND and wght axes follow the temperature (cold sharp and thin, hot round and heavy) and the
cold bevel is a hard chamfer. This window draws the real goo text on its own stage, a
temperature reading like `72°` that follows the slider in the chosen unit, and edits it through the label's own properties,
so what you see is what a dashboard gets.

    poetry run python src/LevityDash/devtools/thermal_lab.py
    poetry run python src/LevityDash/devtools/thermal_lab.py --filmstrip out.png --from -20 --to 45 --count 9   # headless

Left: the reading on a ground, the temperature (a big slider from -30 to 50 C, a number entry, a C/F switch and a Play button
that sweeps it), and a row of small previews at -20, -5, 5, 15, 22, 30, 38 and 45 C so the whole range is in view at once
(click one to jump there). Right: one tab per group of ``ThermalSpec`` (Mapping, Shape, Colour, Wax, Frost, Bevel, Motion), built from the
dataclass fields' metadata (`dataclasses.fields`): a slider for a number, a colour picker for a colour, a checkbox where a
number may be left out (the comfort band). Each tab has *Reset group*. The ``Goo`` tab is the base look the thermal one
starts from (Allo Variable wght 900 ROND 100, depth .015, spread .015, rim .11, dome .155).

- Presets: Default, Lava lamp, Cut ice, Subtle.
- Copy YAML / Save YAML write the label with its ``text-effect`` (only what differs from the defaults); Save PNG writes the
  stage at 2x in full colour; Filmstrip PNG writes the thermometer sweep, -30 to 50 C, as a grid of frames.
- The status line shows the render time and which path made the goo: GPU (googpu.py, a comfortable temperature), CPU
  (gradient and frost are drawn by `thermal_overlay.py`, numpy) or the cut ice (cold enough that the goo is gone).

Not a `pyproject` entry point on purpose, like the Studio: an entry point imports `LevityDash` first, which builds the
config object at import time. `_studio_env.prepare()` (below, only when run as a program) points every LevityDash
directory at a throwaway temp dir before that import, so the lab never reads or writes the real config.

Qt rules this window obeys (learned in the Studio, see CLAUDE.md): never delete or rebuild a scene item or a control
inside its own event (the preview is rebuilt on a 0 ms timer, and Python references are kept), and debounce slider drags
(60 ms; while a slider is held the goo is drawn once, still and at half detail, and the animated full-quality picture
follows 400 ms after release).
"""
import argparse
import dataclasses
import math
import os
import signal
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
if __name__ == '__main__':
	# Before the first LevityDash import: keep the lab off the real config (see _studio_env.py).
	import _studio_env
	_studio_env.prepare()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import yaml
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
	QApplication, QCheckBox, QColorDialog, QDoubleSpinBox, QFileDialog, QFrame, QGraphicsRectItem, QGraphicsView, QHBoxLayout,
	QLabel, QLineEdit, QMenu, QPushButton, QRadioButton, QScrollArea, QSlider, QSplitter, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from LevityDash.devtools._studio_stage import StudioScene, StudioStage, DATA_PRESETS
from LevityDash.lib import light as lightlib
from LevityDash.lib.ui import text_effect, thermal
from LevityDash.lib.ui.colors import backdrop as backdroplib
from LevityDash.lib.ui.colors.color import Color
from LevityDash.lib.ui.font_axes import FontAxes
from LevityDash.lib.ui.frontends.PySide import texteffect as fx
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Label import Label
from LevityDash.lib.ui.thermal import ThermalSpec

#: The preview's real size in pixels (Save PNG writes it at twice this).
STAGE = (760, 360)
#: The little previews' size in pixels, and where they sit on the thermometer (°C).
THUMB = (300, 150)
THUMB_TEMPS = (-20, -5, 5, 15, 22, 30, 38, 45)
#: The slider's range in °C.
T_MIN, T_MAX = -30.0, 50.0
#: How long input must be quiet before the goo is rebuilt; after a slider is let go, with the animation.
SETTLE_MS, ANIMATED_SETTLE_MS = 60, 400

GROUNDS = {
	'dusk':  {'gradient': {0.0: '#2b3a55', 1.0: '#5b6f8f'}, 'angle': 170},
	'light': {'gradient': {0.0: '#dbe1ea', 1.0: '#a9b6c9'}, 'angle': 170},
	'dark':  {'gradient': {0.0: '#0c1018', 1.0: '#232b3a'}, 'angle': 170},
}

#: The goo `thermal` is laid over: the milk goo, set on a temperature reading.
BASE = {'text': '72°', 'font': 'Allo Variable', 'wght': 700, 'rond': 100, 'color': '#fbf7ec', 'tracking': -0.03,
        'depth': 0.015, 'spread': 0.015, 'rim': 0.11, 'dome': 0.155, 'ground': 'dusk'}

#: What the lab starts a spec with over `ThermalSpec`'s own defaults: the label is 700, so cold thins to 400 and hot thickens to 900.
LAB_SPEC = {'wghtCold': 400.0}

#: Looks to start from: the fields of `ThermalSpec` they change (by their dataclass names).
PRESETS = {
	'Default': {},
	'Lava lamp': {'spreadHot': 4.0, 'liquidityHot': 0.45, 'viscosityHot': 0.4, 'glossHot': 0.9, 'waxContrast': 1.4, 'waxInside': 0.65,
	              'wobbleHot': 0.01, 'hotAbove': 14.0},
	'Cut ice': {'solidAt': 0.55, 'solidDepth': 0.055, 'solidStrength': 1.3, 'bevelHardness': 1.0, 'bevelFacets': 8, 'frostAmount': 0.25, 'coldBelow': 16.0},
	'Subtle': {'spreadHot': 1.8, 'glossHot': 0.35, 'waxContrast': 0.7, 'solidAt': 0.95, 'frostAmount': 0.2, 'colourAmount': 0.6, 'wobbleHot': 0.0},
}


def toF(c: float) -> float:
	return c * 9.0 / 5.0 + 32.0


def toC(f: float) -> float:
	return (f - 32.0) * 5.0 / 9.0


def hexOf(color: QColor) -> str:
	return f'#{color.red():02x}{color.green():02x}{color.blue():02x}'


def _decimals(step) -> int:
	if not step:
		return 2
	return max(0, min(4, -int(math.floor(math.log10(step) + 1e-9))))


# Section: controls built from the dataclass metadata

class NumberRow(QWidget):
	"""A slider with its value, for a `float` or `int` field; with `optional` a checkbox that leaves it out (None)."""
	changed = Signal(object)

	def __init__(self, meta: dict, value, integer: bool = False, optional: bool = False):
		super().__init__()
		self.lo, self.hi, self.step = float(meta['min']), float(meta['max']), float(meta['step'] or 0.01)
		self.integer, self.optional = integer, optional
		self.steps = max(1, int(round((self.hi - self.lo) / self.step)))
		self.digits = 0 if integer else _decimals(self.step)
		row = QHBoxLayout(self)
		row.setContentsMargins(0, 0, 0, 0)
		self.check = QCheckBox() if optional else None
		if self.check is not None:
			row.addWidget(self.check)
			self.check.toggled.connect(self._edited)
		self.slider = QSlider(Qt.Orientation.Horizontal)
		self.slider.setRange(0, self.steps)
		self.slider.valueChanged.connect(self._edited)
		row.addWidget(self.slider, 1)
		self.readout = QLabel()
		self.readout.setMinimumWidth(52)
		self.readout.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
		row.addWidget(self.readout)
		self.set(value)

	def sliderValue(self) -> float:
		return self.lo + self.slider.value() * self.step

	def value(self):
		if self.optional and not self.check.isChecked():
			return None
		v = round(self.sliderValue(), self.digits + 2)
		return int(round(v)) if self.integer else v

	def set(self, value):
		for w in (self.slider, self.check):
			if w is not None:
				w.blockSignals(True)
		if self.check is not None:
			self.check.setChecked(value is not None)
		fallback = value if value is not None else (self.lo + self.hi) / 2
		self.slider.setValue(int(round((float(fallback) - self.lo) / self.step)))
		for w in (self.slider, self.check):
			if w is not None:
				w.blockSignals(False)
		self._readout()

	def _readout(self):
		off = self.optional and not self.check.isChecked()
		self.slider.setEnabled(not off)
		self.readout.setText('config' if off else f'{self.sliderValue():.{self.digits}f}')

	def _edited(self, *_):
		self._readout()
		self.changed.emit(self.value())


class ColourRow(QWidget):
	"""A swatch that opens the colour dialog, and the hex beside it."""
	changed = Signal(object)

	def __init__(self, value: str):
		super().__init__()
		row = QHBoxLayout(self)
		row.setContentsMargins(0, 0, 0, 0)
		self.swatch = QPushButton()
		self.swatch.setFixedSize(34, 22)
		self.swatch.clicked.connect(self._pick)
		self.edit = QLineEdit()
		self.edit.setMaximumWidth(90)
		self.edit.editingFinished.connect(self._typed)
		row.addWidget(self.swatch)
		row.addWidget(self.edit)
		row.addStretch(1)
		self.set(value)

	def value(self) -> str:
		return self.edit.text().strip().lower()

	def set(self, value: str):
		self._last = value
		self.edit.setText(value)
		self.swatch.setStyleSheet(f'background: {value}; border: 1px solid #555;')

	def _pick(self):
		chosen = QColorDialog.getColor(QColor(self.value()), self, 'Colour')
		if chosen.isValid():
			self.set(hexOf(chosen))
			self.changed.emit(self.value())

	def _typed(self):
		try:
			thermal.hexToRgb(self.edit.text())
		except ValueError:
			self.set(self._last)
			return
		self._last = self.edit.text().strip().lower()
		self.set(self._last)
		self.changed.emit(self.value())


# Section: a stage (a real label on a ground) used for the big preview and for the little ones

class Stage:
	"""One label on its own scene: the real `Label`, set up as the text effect lab sets it up."""

	def __init__(self, size: tuple[int, int], view: QGraphicsView):
		self.size = size
		self.view = view   # the goo is made at this view's scale, so the stage on screen is the one it is sharp for
		self.scene = StudioScene(self.view)
		self.scene.setSceneRect(QRectF(0, 0, *size))
		self.view.setScene(self.scene)
		self.ground = QGraphicsRectItem(self.scene.sceneRect())
		self.ground.setPen(QPen(Qt.PenStyle.NoPen))
		self.ground.setZValue(-100)
		self.ground.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		self.scene.addItem(self.ground)
		self.stage = StudioStage(self.scene, DATA_PRESETS['Generic 0-100'])
		self.stage.setRect(self.scene.sceneRect())
		self.stage.resizeHandles.setVisible(False)
		self.stage.resizeHandles.setEnabled(False)
		with self.stage.action_pool:
			self.label = Label(parent=self.stage, geometry={'x': 0, 'y': 0, 'width': 1, 'height': 1, 'fillParent': True},
			                   text=BASE['text'], font=BASE['font'], alignment='Center', color=BASE['color'], margins=('4%', '4%', '4%', '4%'))
		flags = self.label.GraphicsItemFlag
		for flag in (flags.ItemIsMovable, flags.ItemIsSelectable, flags.ItemIsFocusable):
			self.label.setFlag(flag, False)
		self.label.setAcceptHoverEvents(False)
		for handles in (self.label.resizeHandles, self.label.marginHandles):
			handles.setEnabled(False)
			handles.setVisible(False)
		self.label.textBox._effectAsync = False   # the thermal goo is made on the spot, so the picture is ready when we read it

	def setGround(self, name: str):
		self.ground.setBrush(backdroplib.decode(GROUNDS[name]).brush(self.scene.sceneRect()))

	def setFont(self, wght: int, rond: int, tracking: float):
		spec = {'wght': wght, 'ROND': rond}
		spec['fallback'] = dict(spec)
		self.label.fontAxes = FontAxes(spec)
		self.label.tracking = tracking

	def render(self, scale: float = 1.0) -> QImage:
		rect = self.scene.sceneRect()
		image = QImage(QSize(max(1, round(rect.width() * scale)), max(1, round(rect.height() * scale))), QImage.Format.Format_ARGB32)
		image.fill(QColor('#000000'))
		painter = QPainter(image)
		painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing | QPainter.RenderHint.SmoothPixmapTransform)
		self.scene.render(painter, QRectF(image.rect()), rect)
		painter.end()
		return image


class Preview(QGraphicsView):
	"""The big stage's view: fitted into the window."""

	def resizeEvent(self, event):
		super().resizeEvent(event)
		if self.scene() is not None:
			self.fitInView(self.scene().sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)


class Thumb(QLabel):
	clicked = Signal(float)

	def __init__(self, temp: float):
		super().__init__()
		self.temp = temp
		self.setAlignment(Qt.AlignmentFlag.AlignCenter)
		self.setMinimumSize(110, 62)
		self.setCursor(Qt.CursorShape.PointingHandCursor)

	def mousePressEvent(self, event):
		self.clicked.emit(self.temp)


# Section: the lab

class ThermalLab(QWidget):
	"""The stage and the temperature on the left, every knob on the right."""

	def __init__(self, stage: tuple[int, int] = None, thumbs: bool = True):
		super().__init__()
		self.setWindowTitle('Thermal goo lab')
		self.resize(1380, 920)
		self.spec = ThermalSpec(**LAB_SPEC)   # the lab starts with the label at 700: cold thins to 400, hot thickens to 900
		self.temp = 31.0
		self.fahrenheit = False
		self.base = dict(BASE)
		self._closed = False
		self._dragging = 0
		self._lastMs = 0.0
		self._lastPath = ''
		self._thumbsOn = thumbs
		self._thumbQueue: list = []
		self._playDir = 1.0
		self._controls: dict[str, QWidget] = {}
		self._stageSize = stage or STAGE
	
		from LevityDash.lib.ui.frontends.PySide import googpu
		googpu.enable()   # a comfortable temperature is the plain goo: GPU where there is OpenGL 4.1 (LEVITY_GOO_GPU=0 keeps the CPU)
		lightlib.override(lightlib.Light(135.0, 35.0, 1.0, 'sun'))

		self.preview = Preview()
		self.main = Stage(self._stageSize, self.preview)
		self.main.label.textBox._effectAsync = True   # a still goo is made on a worker; the old picture stays until it lands
		self.preview.setFrameShape(QFrame.Shape.NoFrame)
		self.preview.setBackgroundBrush(QColor('#080a0e'))
		self.preview.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing | QPainter.RenderHint.SmoothPixmapTransform)
		self.preview.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
		self.preview.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
		self.preview.setMinimumSize(420, 220)
		self.small = Stage(THUMB, QGraphicsView())

		self.applyTimer = QTimer(self, singleShot=True, interval=SETTLE_MS, timeout=self._apply)
		self.thumbTimer = QTimer(self, singleShot=True, interval=500, timeout=self._startThumbs)
		self.playTimer = QTimer(self, interval=80, timeout=self._playStep)
		self.rebuildTimer = QTimer(self, singleShot=True, interval=0)

		self._build()
		self._applyBase()
		self._apply()
		self._scheduleThumbs()

	# -- chrome --

	def _build(self):
		outer = QHBoxLayout(self)
		outer.setContentsMargins(0, 0, 0, 0)
		split = QSplitter(Qt.Orientation.Horizontal)
		outer.addWidget(split)

		left = QWidget()
		lbox = QVBoxLayout(left)
		lbox.setContentsMargins(8, 8, 8, 8)
		lbox.addWidget(self.preview, 1)
		lbox.addLayout(self._temperatureBar())
		lbox.addWidget(self._thumbRow())
		self.status = QLabel('')
		self.status.setWordWrap(True)
		lbox.addWidget(self.status)
		split.addWidget(left)

		side = QWidget()
		side.setMinimumWidth(500)
		side.setMaximumWidth(680)
		sbox = QVBoxLayout(side)
		sbox.setContentsMargins(8, 8, 8, 8)
		sbox.addLayout(self._buttons())
		self.tabs = QTabWidget()
		self.tabs.setUsesScrollButtons(False)
		for group, specFields in thermal.groups().items():
			self.tabs.addTab(self._groupTab(group, specFields), group)
		self.tabs.addTab(self._gooTab(), 'Goo')
		sbox.addWidget(self.tabs, 1)
		split.addWidget(side)
		split.setStretchFactor(0, 1)
		split.setStretchFactor(1, 0)
		split.setSizes([900, 480])

	def _buttons(self) -> QHBoxLayout:
		bar = QHBoxLayout()
		presets = QToolButton()
		presets.setText('Presets')
		presets.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
		menu = QMenu(presets)
		for name in PRESETS:
			menu.addAction(name, lambda name=name: self.loadPreset(name))
		presets.setMenu(menu)
		bar.addWidget(presets)
		for text, slot in (('Copy YAML', self.copyYaml), ('Save YAML', self.saveYaml), ('Save PNG', self.savePng), ('Filmstrip', self.saveFilmstrip)):
			button = QPushButton(text)
			button.clicked.connect(slot)
			bar.addWidget(button)
		bar.addStretch(1)
		return bar

	def _temperatureBar(self) -> QHBoxLayout:
		box = QVBoxLayout()
		self.big = QLabel()
		font = self.big.font()
		font.setPointSize(22)
		font.setBold(True)
		self.big.setFont(font)
		box.addWidget(self.big)
		row = QHBoxLayout()
		self.tempSlider = QSlider(Qt.Orientation.Horizontal)
		self.tempSlider.setRange(int(T_MIN * 10), int(T_MAX * 10))
		self.tempSlider.setMinimumHeight(34)
		self.tempSlider.setValue(int(self.temp * 10))
		self._watchSlider(self.tempSlider)
		self.tempSlider.valueChanged.connect(lambda v: self.setTemperature(v / 10.0, fromSlider=True))
		row.addWidget(self.tempSlider, 1)
		self.tempSpin = QDoubleSpinBox()
		self.tempSpin.setDecimals(1)
		self.tempSpin.setSingleStep(0.5)
		self.tempSpin.setKeyboardTracking(False)
		self.tempSpin.valueChanged.connect(lambda v: self.setTemperature(toC(v) if self.fahrenheit else v, fromSpin=True))
		row.addWidget(self.tempSpin)
		self.unitC, self.unitF = QRadioButton('°C'), QRadioButton('°F')
		self.unitC.setChecked(True)
		self.unitF.toggled.connect(self._unitChanged)
		row.addWidget(self.unitC)
		row.addWidget(self.unitF)
		self.play = QPushButton('Play')
		self.play.setCheckable(True)
		self.play.toggled.connect(self._playToggled)
		row.addWidget(self.play)
		self.animateCheck = QCheckBox('Animate')
		self.animateCheck.setChecked(True)
		self.animateCheck.setToolTip('Let the wax stir (off draws one still)')
		self.animateCheck.toggled.connect(lambda _: self._schedule())
		row.addWidget(self.animateCheck)
		box.addLayout(row)
		self._syncTempUi()
		wrapper = QHBoxLayout()
		wrapper.addLayout(box)
		return wrapper

	def _thumbRow(self) -> QWidget:
		holder = QWidget()
		row = QHBoxLayout(holder)
		row.setContentsMargins(0, 0, 0, 0)
		row.setSpacing(4)
		self.thumbs: list[Thumb] = []
		self.thumbCaptions: list[QLabel] = []
		for temp in THUMB_TEMPS:
			cell = QVBoxLayout()
			thumb = Thumb(float(temp))
			thumb.clicked.connect(lambda t: self.setTemperature(t))
			caption = QLabel()
			caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
			cell.addWidget(thumb, 1)
			cell.addWidget(caption)
			row.addLayout(cell, 1)
			self.thumbs.append(thumb)
			self.thumbCaptions.append(caption)
		self._captionThumbs()
		holder.setMaximumHeight(130)
		return holder

	def _groupTab(self, group: str, fields: list) -> QWidget:
		page = QWidget()
		box = QVBoxLayout(page)
		for f in fields:
			meta = f.metadata
			row = QVBoxLayout()
			title = QLabel(meta['label'])
			title.setToolTip(meta.get('note') or '')
			kind = meta['kind']
			value = getattr(self.spec, f.name)
			if kind in ('float', 'int', 'optfloat'):
				widget = NumberRow(meta, value, integer=kind == 'int', optional=kind == 'optfloat')
			elif kind == 'colour':
				widget = ColourRow(value)
			else:
				continue
			widget.setToolTip(meta.get('note') or '')
			widget.changed.connect(lambda v, name=f.name: self._specChanged(name, v))
			if isinstance(widget, NumberRow):
				self._watchSlider(widget.slider)
			self._controls[f.name] = widget
			if kind in ('float', 'int', 'optfloat'):
				line = QHBoxLayout()
				title.setMinimumWidth(150)
				line.addWidget(title)
				line.addWidget(widget, 1)
				row.addLayout(line)
			else:
				row.addWidget(title)
				row.addWidget(widget)
			box.addLayout(row)
		box.addStretch(1)
		reset = QPushButton(f'Reset {group}')
		reset.clicked.connect(lambda: self.resetGroup(group))
		box.addWidget(reset, 0, Qt.AlignmentFlag.AlignLeft)
		area = QScrollArea()
		area.setWidgetResizable(True)
		area.setFrameShape(QFrame.Shape.NoFrame)
		area.setWidget(page)
		return area

	def _gooTab(self) -> QWidget:
		page = QWidget()
		box = QVBoxLayout(page)
		self.baseControls: dict[str, NumberRow] = {}
		for key, label, lo, hi, step in (('wght', 'Weight (wght)', 100, 900, 10), ('rond', 'Roundness (ROND)', 0, 100, 1), ('tracking', 'Tracking', -0.1, 0.3, 0.005),
		                                  ('depth', 'Depth', 0.0, 0.1, 0.0025), ('spread', 'Spread', 0.0, 0.1, 0.0025), ('rim', 'Rim', 0.0, 1.0, 0.01),
		                                  ('dome', 'Dome', 0.0, 0.5, 0.005)):
			row = NumberRow({'min': lo, 'max': hi, 'step': step}, self.base[key], integer=key in ('wght', 'rond'))
			row.changed.connect(lambda v, key=key: self._baseChanged(key, v))
			self._watchSlider(row.slider)
			self.baseControls[key] = row
			line = QHBoxLayout()
			name = QLabel(label)
			name.setMinimumWidth(150)
			line.addWidget(name)
			line.addWidget(row, 1)
			box.addLayout(line)
		ground = QHBoxLayout()
		ground.addWidget(QLabel('Ground'))
		self.groundButtons = {}
		for name in GROUNDS:
			button = QRadioButton(name)
			button.setChecked(name == self.base['ground'])
			button.toggled.connect(lambda on, name=name: on and self._groundChanged(name))
			self.groundButtons[name] = button
			ground.addWidget(button)
		ground.addStretch(1)
		box.addLayout(ground)
		box.addStretch(1)
		return page

	# -- state --

	def _watchSlider(self, slider: QSlider):
		slider.sliderPressed.connect(self._press)
		slider.sliderReleased.connect(self._release)

	def _press(self):
		self._dragging += 1

	def _release(self):
		self._dragging = max(0, self._dragging - 1)
		self.applyTimer.start(ANIMATED_SETTLE_MS if self.animateCheck.isChecked() else SETTLE_MS)
		self._scheduleThumbs()

	def _specChanged(self, name: str, value):
		self.spec = dataclasses.replace(self.spec, **{name: value})
		self._schedule()
		self._scheduleThumbs()

	def _baseChanged(self, key: str, value):
		self.base[key] = value
		if key in ('wght', 'rond', 'tracking'):
			for stage in (self.main, self.small):
				stage.setFont(int(self.base['wght']), int(self.base['rond']), float(self.base['tracking']))
		self._schedule()
		self._scheduleThumbs()

	def _groundChanged(self, name: str):
		self.base['ground'] = name
		for stage in (self.main, self.small):
			stage.setGround(name)
		self._schedule()
		self._scheduleThumbs()

	def reading(self, celsius: float) -> str:
		"""The text of a temperature reading in the unit on show: `72°`."""
		value = toF(celsius) if self.fahrenheit else celsius
		return f'{round(value):d}°'.replace('-0°', '0°')

	def setTemperature(self, celsius: float, fromSlider: bool = False, fromSpin: bool = False):
		celsius = max(-90.0, min(70.0, float(celsius)))
		self.temp = celsius
		if not fromSlider:
			self.tempSlider.blockSignals(True)
			self.tempSlider.setValue(int(round(max(T_MIN, min(T_MAX, celsius)) * 10)))
			self.tempSlider.blockSignals(False)
		if not fromSpin:
			self._syncTempUi()
		self._readout()
		self._schedule()

	def _syncTempUi(self):
		shown = toF(self.temp) if self.fahrenheit else self.temp
		low, high = (toF(-90), toF(70)) if self.fahrenheit else (-90, 70)
		self.tempSpin.blockSignals(True)
		self.tempSpin.setRange(low, high)
		self.tempSpin.setValue(shown)
		self.tempSpin.setSuffix(' °F' if self.fahrenheit else ' °C')
		self.tempSpin.blockSignals(False)
		self._readout()

	def _readout(self):
		low, high = self._band()
		h = thermal.heat(self.spec, self.temp, low, high)
		kind = 'comfortable' if h == 0 else (f'wax {h:.2f}' if h > 0 else f'frost {-h:.2f}')
		self.big.setText(f'{self.temp:.1f} °C  ·  {toF(self.temp):.1f} °F  ·  {kind}   (comfort {low:g} to {high:g} °C)')

	def _band(self) -> tuple[float, float]:
		low, high = thermal.comfortBand()
		return (self.spec.comfortLow if self.spec.comfortLow is not None else low, self.spec.comfortHigh if self.spec.comfortHigh is not None else high)

	def _unitChanged(self, fahrenheit: bool):
		self.fahrenheit = fahrenheit
		self._syncTempUi()
		self._captionThumbs()
		self._schedule()
		self._scheduleThumbs()

	def _captionThumbs(self):
		for thumb, caption in zip(self.thumbs, self.thumbCaptions):
			caption.setText(f'{toF(thumb.temp):.0f} °F' if self.fahrenheit else f'{thumb.temp:.0f} °C')

	def _playToggled(self, on: bool):
		self.play.setText('Stop' if on else 'Play')
		if on:
			self.playTimer.start()
		else:
			self.playTimer.stop()
			self._schedule()

	def _playStep(self):
		t = self.temp + self._playDir * 0.6
		if t >= T_MAX or t <= T_MIN:
			self._playDir = -self._playDir
			t = max(T_MIN, min(T_MAX, t))
		self.setTemperature(t)

	def loadPreset(self, name: str):
		self.spec = dataclasses.replace(ThermalSpec(**LAB_SPEC), **PRESETS[name])
		self._pushSpec()
		self._schedule()
		self._scheduleThumbs()
		self.status.setText(f'Preset {name}')

	def resetGroup(self, group: str):
		defaults = ThermalSpec(**LAB_SPEC)
		self.spec = dataclasses.replace(self.spec, **{f.name: getattr(defaults, f.name) for f in thermal.groups()[group]})
		self._pushSpec()
		self._schedule()
		self._scheduleThumbs()

	def _pushSpec(self):
		for name, widget in self._controls.items():
			widget.set(getattr(self.spec, name))
		self._readout()

	# -- building the goo --

	def _applyBase(self):
		for stage in (self.main, self.small):
			stage.setGround(self.base['ground'])
			stage.setFont(int(self.base['wght']), int(self.base['rond']), float(self.base['tracking']))
			stage.label.textBox.value = self.reading(self.temp)
			stage.label.color = Color(self.base['color'])

	def effectDict(self, temp: float, still: bool = False, supersample: int = 2) -> dict:
		"""The `text-effect` a dashboard would hold for this temperature."""
		effect = {'style': 'goo', 'depth': self.base['depth'], 'spread': self.base['spread'], 'rim': self.base['rim'], 'dome': self.base['dome']}
		if supersample != 2:
			effect['supersample'] = supersample
		effect['thermal'] = thermal.ThermalSetting(temp, self.spec).encode()
		return effect

	def _schedule(self):
		if not self._closed:
			self.applyTimer.start(SETTLE_MS)

	def _apply(self):
		if self._closed:
			return
		dragging = bool(self._dragging) or self.playTimer.isActive()
		still = dragging or not self.animateCheck.isChecked()
		started = time.perf_counter()
		self.rendered = self.setEffect(self.main, self.temp, still=still, supersample=1 if dragging else 2)
		self._lastMs = (time.perf_counter() - started) * 1000.0
		self._status(still, dragging)
		self._readout()

	def setEffect(self, stage: Stage, temp: float, still: bool = True, supersample: int = 2) -> str:
		"""Put the reading and the goo for `temp` on `stage`; returns an error text, or ''."""
		from LevityDash.lib.ui.frontends.PySide import googpu
		googpu.lastTimings.clear()
		try:
			effect = text_effect.parse(self.effectDict(temp, supersample=supersample))
		except ValueError as error:
			return str(error)
		stage.label.textBox.value = self.reading(temp)
		stage.label.textBox._thermalStill = still
		stage.label.textEffect = (effect,)
		QApplication.processEvents()
		return ''

	def _status(self, still: bool, dragging: bool):
		from LevityDash.lib.ui.frontends.PySide import googpu
		layer = self.main.label.textBox._effectLayers[0] if self.main.label.textBox._effectLayers else None
		if self.rendered:
			self.status.setText(f'Error: {self.rendered}')
			return
		if googpu.lastTimings:
			path = f'GPU ({googpu.lastTimings["total"]:.0f} ms of it)'
		elif layer is not None and layer._thermal is not None and layer._thermal.solid is not None:
			path = 'cut ice (the goo is gone)'
		elif layer is not None and layer._thermal is not None:
			path = 'CPU (graded goo)' + (', still' if still else ', animated') + (', half detail' if dragging else '')
		else:
			path = 'CPU'
		self._lastPath = path
		stamp = datetime.now().strftime('%-I:%M:%S')
		self.status.setText(f'Ready · {self._lastMs:.0f} ms · {path} · {self.temp:.1f} °C · {stamp}')

	# -- the little previews, one per event so the window stays alive --

	def _scheduleThumbs(self):
		if self._thumbsOn and not self._closed:
			self.thumbTimer.start()

	def _startThumbs(self):
		if self._dragging or self.playTimer.isActive():
			self.thumbTimer.start()
			return
		self._thumbQueue = list(range(len(self.thumbs)))
		QTimer.singleShot(0, self._nextThumb)

	def _nextThumb(self):
		if self._closed or not self._thumbQueue:
			return
		if self._dragging:
			self._thumbQueue = []
			self._scheduleThumbs()
			return
		index = self._thumbQueue.pop(0)
		thumb = self.thumbs[index]
		if not self.setEffect(self.small, thumb.temp, still=True):
			image = self.small.render(1.0)
			thumb.setPixmap(QPixmap.fromImage(image).scaled(thumb.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
		QTimer.singleShot(0, self._nextThumb)

	# -- output --

	def labelItem(self) -> dict:
		item = {'type': 'text', 'text': self.reading(self.temp), 'font': self.base['font']}
		axes = {'wght': int(self.base['wght']), 'ROND': int(self.base['rond'])}
		axes['fallback'] = dict(axes)
		item['font-axes'] = axes
		if self.base['tracking']:
			item['tracking'] = self.base['tracking']
		item['color'] = self.base['color']
		item['geometry'] = {'x': '4%', 'y': '4%', 'width': '92%', 'height': '92%'}
		item['text-effect'] = text_effect.parse(self.effectDict(self.temp)).encode()
		return item

	def exportYaml(self) -> str:
		document = {'background': dict(GROUNDS[self.base['ground']]), 'items': [self.labelItem()]}
		header = ('# Made with the thermal goo lab (devtools/thermal_lab.py).\n'
		          '# `thermal.temperature` is a number in °C today; only what differs from the defaults is written.\n')
		return header + yaml.safe_dump(document, sort_keys=False, allow_unicode=True, default_flow_style=None)

	def copyYaml(self):
		text = self.exportYaml()
		QApplication.clipboard().setText(text)
		self.status.setText(f'Copied {len(text.splitlines())} lines of YAML to the clipboard')

	def saveYaml(self):
		name, _ = QFileDialog.getSaveFileName(self, 'Save the label as', 'thermal-goo.levity', 'Levity (*.levity)')
		if name:
			Path(name).write_text(self.exportYaml(), encoding='utf-8')
			self.status.setText(f'Saved {name}')

	def grabMain(self, scale: float = 2.0, temp: float = None) -> QImage:
		"""The stage in full detail and still, at `scale` times its size: the view is zoomed and the goo's pixel cap lifted
		while it is built, so the picture is made at that size and not stretched."""
		from PySide6.QtGui import QTransform
		box = self.main.label.textBox
		savedCap, savedAsync, savedTransform = fx.MAX_GOO_PIXELS, box._effectAsync, self.preview.transform()
		fx.MAX_GOO_PIXELS, box._effectAsync = int(savedCap * scale * scale * 1.2), False
		self.preview.setTransform(QTransform.fromScale(scale, scale))
		try:
			self.setEffect(self.main, self.temp if temp is None else temp, still=True)
			return self.main.render(scale)
		finally:
			fx.MAX_GOO_PIXELS, box._effectAsync = savedCap, savedAsync
			self.preview.setTransform(savedTransform)

	def savePng(self):
		name, _ = QFileDialog.getSaveFileName(self, 'Save the preview as', 'thermal-goo.png', 'PNG (*.png)')
		if name:
			image = self.grabMain(2.0)
			self.status.setText(f'Saved {name} at {image.width()}x{image.height()} (2x, full colour)' if image.save(name, 'PNG') else f'Could not write {name}')
			self._apply()

	def filmstripImage(self, temps=None, columns: int = 3, scale: float = 1.0) -> QImage:
		"""The thermometer sweep as a grid of frames, each captioned with its temperature (°C and °F)."""
		temps = list(temps) if temps is not None else [T_MIN + i * (T_MAX - T_MIN) / 8 for i in range(9)]
		cell = (self._stageSize[0] // 2, self._stageSize[1] // 2)
		stage = Stage(cell, QGraphicsView())
		stage.setGround(self.base['ground'])
		stage.setFont(int(self.base['wght']), int(self.base['rond']), float(self.base['tracking']))
		stage.label.color = Color(self.base['color'])
		rows = math.ceil(len(temps) / columns)
		cw, ch, cap = round(cell[0] * scale), round(cell[1] * scale), 26
		sheet = QImage(cw * columns, (ch + cap) * rows, QImage.Format.Format_ARGB32)
		sheet.fill(QColor('#10131a'))
		p = QPainter(sheet)
		p.setPen(QColor('#dfe6f2'))
		for i, t in enumerate(temps):
			self.setEffect(stage, t, still=True)
			x, y = (i % columns) * cw, (i // columns) * (ch + cap)
			p.drawImage(x, y, stage.render(scale))
			low, high = self._band()
			h = thermal.heat(self.spec, t, low, high)
			own, ownW = float(self.base['rond']), float(self.base['wght'])
			axes = thermal.resolve(self.spec, t, low, high, rond=own, wght=ownW).axes or {}
			rond, wght = axes.get('ROND', own), axes.get('wght', ownW)
			p.drawText(QRectF(x, y + ch, cw, cap), Qt.AlignmentFlag.AlignCenter, f'{t:.0f}°C {toF(t):.0f}°F · heat {h:+.2f} · wght {wght:.0f} · ROND {rond:.0f}')
		p.end()
		return sheet

	def saveFilmstrip(self):
		name, _ = QFileDialog.getSaveFileName(self, 'Save the filmstrip as', 'thermal-filmstrip.png', 'PNG (*.png)')
		if name:
			image = self.filmstripImage(scale=1.0)
			self.status.setText(f'Saved {name} ({image.width()}x{image.height()})' if image.save(name, 'PNG') else f'Could not write {name}')

	# -- life --

	def closeEvent(self, event):
		self.shutdown()
		super().closeEvent(event)

	def shutdown(self):
		if self._closed:
			return
		self._closed = True
		for timer in (self.applyTimer, self.thumbTimer, self.playTimer, self.rebuildTimer):
			timer.stop()
		lightlib.override(None)


# Section: program

def main(argv=None) -> int:
	parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument('--stage', default='%dx%d' % STAGE, help='the preview size in pixels (default %dx%d)' % STAGE)
	parser.add_argument('--filmstrip', metavar='PNG', help='write the thermometer sweep to PNG and exit (no window)')
	parser.add_argument('--from', dest='first', type=float, default=-20.0, help='filmstrip: first temperature, °C (default -20)')
	parser.add_argument('--to', dest='last', type=float, default=45.0, help='filmstrip: last temperature, °C (default 45)')
	parser.add_argument('--count', type=int, default=9, help='filmstrip: how many frames (default 9)')
	parser.add_argument('--columns', type=int, default=3, help='filmstrip: columns (default 3)')
	parser.add_argument('--unit', choices=('C', 'F'), default='C', help='the unit of the reading (default C)')
	parser.add_argument('--scale', type=float, default=1.0, help='filmstrip: pixel scale (default 1)')
	parser.add_argument('--single', metavar='DIR', help='with --filmstrip: also write each frame as DIR/<temp>.png at 2x')
	args = parser.parse_args(argv)
	size = STAGE
	if 'x' in args.stage:
		w, h = args.stage.lower().split('x', 1)
		size = (max(160, int(w)), max(120, int(h)))
	app = QApplication.instance() or QApplication(sys.argv)
	app.setStyle('Fusion')
	window = ThermalLab(stage=size, thumbs=not args.filmstrip)
	window.fahrenheit = args.unit == 'F'
	if args.filmstrip:
		count = max(2, args.count)
		temps = [args.first + i * (args.last - args.first) / (count - 1) for i in range(count)]
		image = window.filmstripImage(temps, columns=max(1, args.columns), scale=args.scale)
		ok = image.save(args.filmstrip, 'PNG')
		print(f'{"wrote" if ok else "could not write"} {args.filmstrip} {image.width()}x{image.height()}')
		if args.single:
			Path(args.single).mkdir(parents=True, exist_ok=True)
			for t in temps:
				one = window.grabMain(2.0, temp=t)
				one.save(str(Path(args.single) / f'{t:+.0f}C.png'), 'PNG')
		window.shutdown()
		return 0 if ok else 1
	window.show()
	app.lastWindowClosed.connect(app.quit)
	signal.signal(signal.SIGTERM, lambda *_: app.quit())
	signal.signal(signal.SIGINT, lambda *_: app.quit())
	wake = QTimer()
	wake.start(200)
	wake.timeout.connect(lambda: None)
	return app.exec()


if __name__ == '__main__':
	raise SystemExit(main())
