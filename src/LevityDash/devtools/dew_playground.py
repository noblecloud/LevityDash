#!/usr/bin/env python3
"""Dew and frost playground (dev only): the real Qt Quick glass and the real model, in one window.

	python src/LevityDash/devtools/dew_playground.py
	python src/LevityDash/devtools/dew_playground.py --scenario frost-sunrise --time 32 --shot out.png
	python src/LevityDash/devtools/dew_playground.py --selftest
	python src/LevityDash/devtools/dew_playground.py --list
	python src/LevityDash/devtools/dew_playground.py --scenario clear-calm --whole --shot dew.png

The card is the board's own `devtools/glass_quick/GlassEffect.qml` (`GlassPane.qml`, `frost.qml`'s look, `shaders/dew_beads`,
`dew_drops` and `ice`), over the app's `lib/ui/dewfrost.py` model (`Weather`, `conditions`, `step`, `mode`) — no port of either.
Scenario buttons set the brief's weather cases; the sliders edit the weather; the time-of-night slider runs 18:00 to noon next day
and `Play the night` crosses it in 45 seconds. The model advances a minute at a time, as `weatherfeed.dewNow()` does, with the same
caps (`AUTO_DEW_MOST`, `AUTO_ICE_MOST`, `FROZEN_DEW_FROST`) and hysteresis.

A scenario is a short weather script: `stages` of slider values, each taking effect at a clock hour (18:00 .. 36:00, so 06:00 is
30). Moving the clock across a stage boundary swaps the sliders to that stage; editing a slider edits the current stage. This is
how "clear night, grey morning" or "frost stays under an overcast morning" keep a cold, clear night while the morning changes.

`Copy settings` copies the current program as a `DEFAULTS = {...}` block; pasting it over `DEFAULTS` below (or into the Settings
box and pressing `Apply text`) makes it the defaults. `Reset` goes back to the file's `DEFAULTS`.
"""
import argparse
import ast
import atexit
import importlib.util
import math
import os
import pprint
import shutil
import signal
import sys
import tempfile
import time
import traceback
from dataclasses import dataclass
from pathlib import Path

sys.dont_write_bytecode = True

from PySide6.QtCore import QObject, QPoint, QRect, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFontDatabase, QImage, QPainter
from PySide6.QtQuick import QQuickView
from PySide6.QtWidgets import (
	QApplication, QButtonGroup, QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea,
	QSlider, QSizePolicy, QSplitter, QVBoxLayout, QWidget,
)

HERE = Path(__file__).resolve().parent
QML_DIR = HERE / 'glass_quick'
MODEL_PATH = HERE.parent / 'lib' / 'ui' / 'dewfrost.py'
RAIN_PATH = HERE.parent / 'lib' / 'ui' / 'rainglass.py'

#: Kept in step with `weatherfeed.AUTO_ICE_MOST`, `AUTO_DEW_MOST` and `FROZEN_DEW_FROST`; tests/ui/test_dew_playground.py pins them.
AUTO_ICE_MOST, AUTO_DEW_MOST, FROZEN_DEW_FROST = 1.0, 1.0, 0.0
START, END = 18.0, 36.0          # the night runs 18:00 to 12:00 the next day (clock hours)
PLAY_SECONDS = 45.0              # the whole night 18:00 -> 36:00
SEED = 3.0


def _load(name: str, path: Path):
	spec = importlib.util.spec_from_file_location(name, path)
	module = importlib.util.module_from_spec(spec)
	sys.modules[spec.name] = module
	spec.loader.exec_module(module)
	return module


M = _load('dew_playground_dewfrost', MODEL_PATH)
Weather, State = M.Weather, M.State
_rainglass = None


def rainAmount(rate) -> float:
	"""The rain on the pane, 0..1, from a rate in mm/h (`rainglass.fromRate`, as `glass: {rain: auto}` reads it)."""
	global _rainglass
	if _rainglass is None:
		_rainglass = _load('dew_playground_rainglass', RAIN_PATH)
	return float(_rainglass.fromRate(float(rate or 0.0)))


# -- the clock and the synthetic weather --

def sunAltitude(hour: float) -> float:
	"""A mid-latitude sun: 0 at 06:00 and 18:00, 60 degrees at noon, -60 at midnight (the stand-in for lib/light.py)."""
	return 60.0 * math.sin(math.radians((hour % 24.0 - 6.0) * 15.0))


def smooth(x: float) -> float:
	x = max(0.0, min(1.0, x))
	return x * x * (3.0 - 2.0 * x)


def clearSky(low, mid, high) -> float:
	low = 50.0 if low is None else low
	mid = 50.0 if mid is None else mid
	high = 0.0 if high is None else high
	return (1.0 - M.CLOUD_LOW * low / 100.0) * (1.0 - M.CLOUD_MID * mid / 100.0) * (1.0 - M.CLOUD_HIGH * high / 100.0)


def clock(hour: float) -> str:
	total = int(round((hour % 24.0) * 60)) % (24 * 60)
	return f'{total // 60:02d}:{total % 60:02d}'


# -- settings, stages and the scenario scripts --

SETTING_KEYS = ('air', 'dew', 'low', 'mid', 'high', 'wind', 'measured', 'surface', 'sun', 'rain')

#: key, label, low, high, step, unit
SLIDERS = (
	('air', 'Air temperature', -25.0, 30.0, 0.5, '°C'),
	('dew', 'Dew point', -30.0, 30.0, 0.5, '°C'),
	('low', 'Low cloud', 0.0, 100.0, 5.0, '%'),
	('mid', 'Mid cloud', 0.0, 100.0, 5.0, '%'),
	('high', 'High cloud', 0.0, 100.0, 5.0, '%'),
	('wind', 'Wind', 0.0, 12.0, 0.25, 'm/s'),
	('surface', 'Measured surface', -20.0, 30.0, 0.5, '°C'),
	('sun', 'Sun (× clear-sky shortwave)', 0.0, 1.5, 0.05, ''),
	('rain', 'Rain', 0.0, 5.0, 0.25, 'mm/h'),
)
SLIDER_BOUNDS = {key: (low, high) for key, _, low, high, _, _ in SLIDERS}

BASE = dict(air=8.0, dew=7.0, low=0.0, mid=0.0, high=0.0, wind=0.0, measured=False, surface=6.0, sun=1.0, rain=0.0)


def settings(**changes) -> dict:
	"""A fresh slider-value dict; `missing` names readings the station does not have ('cloud', 'wind')."""
	out = dict(BASE)
	out['missing'] = []
	out.update(changes)
	return out


SCENARIOS = {
	'clear-calm': {
		'label': 'Dew morning · full mist', 'hour': 29.5, 'verdict': 'dew', 'mode': 'dew',
		'title': 'dew morning  ·  air 8 °C, dew point 7 °C  ·  dense microscopic beads over the whole pane',
		'stages': [(18.0, settings())],
	},
	'overcast': {
		'label': 'Overcast (low 100%) · none', 'hour': 29.5, 'verdict': 'none', 'mode': 'none',
		'title': 'overcast  ·  low cloud 100 %, air 8 °C, dew point 7 °C',
		'stages': [(18.0, settings(low=100.0))],
	},
	'windy': {
		'label': 'Wind 6 m/s · none', 'hour': 29.5, 'verdict': 'none', 'mode': 'none',
		'title': 'clear but windy  ·  6 m/s, air 8 °C, dew point 7 °C',
		'stages': [(18.0, settings(wind=6.0))],
	},
	'air-frost': {
		'label': 'Air +3 °C → hoar', 'hour': 29.5, 'verdict': 'hoar', 'mode': 'hoar',
		'title': 'hoar frost  ·  air +3 °C, dew point 1 °C  ·  the surface is under 0 °C  ·  full frosting',
		'stages': [(18.0, settings(air=3.0, dew=1.0))],
	},
	'black-frost': {
		'label': 'Black frost (+3 / −9)', 'hour': 29.5, 'verdict': 'black frost', 'mode': 'black frost',
		'title': 'black frost  ·  surface under 0 °C, air too dry  ·  nothing drawn',
		'stages': [(18.0, settings(air=3.0, dew=-9.0))],
	},
	'heavy-hoar': {
		'label': 'Heavy hoar (−5 / −6)', 'hour': 29.5, 'verdict': 'hoar', 'mode': 'hoar',
		'title': 'heavy hoar  ·  air −5 °C, dew point −6 °C  ·  the pane frosted over, rim rime and crystal grain',
		'stages': [(18.0, settings(air=-5.0, dew=-6.0))],
	},
	'dry-spread': {
		'label': 'Dry air (12 / 4) · none', 'hour': 29.5, 'verdict': 'none', 'mode': 'none',
		'title': 'dry air  ·  air 12 °C, dew point 4 °C  ·  spread too big',
		'stages': [(18.0, settings(air=12.0, dew=4.0))],
	},
	'frost-sunrise': {
		'label': 'Frost at 06:00 burns off', 'hour': 29.75, 'verdict': 'hoar', 'mode': 'hoar',
		'title': 'hoar frost at 06:00  ·  clear sunrise, air +2 °C  ·  goes wet, then gone',
		'stages': [(18.0, settings(air=2.0, dew=0.0, wind=0.5))],
	},
	'grey-still': {
		'label': 'Grey still morning · lingers', 'hour': 31.0, 'verdict': 'none', 'mode': 'dew',
		'title': 'dew from a clear night  ·  grey, still morning keeps the beads',
		'stages': [
			(18.0, settings(air=10.0, dew=7.0, wind=0.2)),
			(30.0, settings(air=10.0, dew=7.0, low=40.0, mid=40.0, wind=0.2)),
		],
	},
	'dew-sunrise': {
		'label': 'Dew at 06:00 dries fast', 'hour': 29.5, 'verdict': 'dew', 'mode': 'dew',
		'title': 'dew at 06:00  ·  clear sunrise, light wind  ·  gone in an hour or two',
		'stages': [(18.0, settings(air=10.0, dew=7.0, wind=0.5))],
	},
	'rain': {
		'label': 'Rain · washes it, no dew', 'hour': 29.5, 'verdict': 'none', 'mode': 'none',
		'title': 'rain falling  ·  the rain on the glass takes over, no dew for now',
		'stages': [(18.0, settings(air=8.0, dew=7.0, rain=1.5))],
	},
	'missing': {
		'label': 'No cloud/wind · half cap', 'hour': 29.5, 'verdict': 'dew', 'mode': 'dew',
		'title': 'no cloud and no wind reading  ·  assumed half clear, calm-ish, capped at 0.5',
		'stages': [(18.0, settings(missing=['cloud', 'wind']))],
	},
	'frost-overcast': {
		'label': 'Overcast −2 °C · frost stays', 'hour': 33.0, 'verdict': 'black frost', 'mode': 'hoar',
		'title': 'hoar from a clear cold night  ·  overcast −2 °C all morning  ·  it stays',
		'stages': [
			(18.0, settings(air=-5.0, dew=-6.0)),
			(30.0, settings(air=-2.0, dew=-4.0, low=100.0, wind=1.0)),
		],
	},
}

DEFAULTS = {
	'scenario': 'clear-calm',
	'hour': 29.5,
	'stages': [
		{'from': 18.0, 'air': 8.0, 'dew': 7.0, 'low': 0.0, 'mid': 0.0, 'high': 0.0, 'wind': 0.0,
		 'measured': False, 'surface': 6.0, 'sun': 1.0, 'rain': 0.0, 'missing': []},
	],
}


def _bounded(key, value, default):
	low, high = SLIDER_BOUNDS[key]
	try:
		number = float(value)
	except (TypeError, ValueError):
		number = default
	if not math.isfinite(number):
		number = default
	return max(low, min(high, number))


def cloneStage(stage: dict) -> dict:
	out = {'from': max(START, min(END, float(stage.get('from', START) or START)))}
	for key in SETTING_KEYS:
		if key == 'measured':
			out[key] = bool(stage.get(key, BASE[key]))
		else:
			out[key] = _bounded(key, stage.get(key, BASE[key]), BASE[key])
	out['missing'] = [name for name in (stage.get('missing') or ()) if name in ('cloud', 'wind')]
	return out


def normalizeProgram(stages) -> list:
	"""Stages sorted by clock hour, first taking effect at 18:00; at least one stage."""
	out = [cloneStage(row) for row in (stages or ()) if isinstance(row, dict)]
	if not out:
		out = [cloneStage({'from': START, **settings()})]
	out.sort(key=lambda stage: stage['from'])
	out[0]['from'] = START
	return [stage for stage in out if stage['from'] <= END]


def scenarioProgram(name: str) -> list:
	return normalizeProgram([{'from': when, **values} for when, values in SCENARIOS[name]['stages']])


def stageIndexAt(program: list, hour: float) -> int:
	index = 0
	for i, stage in enumerate(program):
		if hour >= stage['from']:
			index = i
	return index


def stageAt(program: list, hour: float) -> dict:
	return program[stageIndexAt(program, hour)]


def weatherAt(program: list, hour: float) -> Weather:
	"""The weather at a clock hour from the stage in effect: sliders, the sun's altitude and shortwave, the model's None readings."""
	stage = stageAt(program, hour)
	missing = stage.get('missing') or []
	low, mid, high = (None, None, None) if 'cloud' in missing else (stage['low'], stage['mid'], stage['high'])
	wind = None if 'wind' in missing else stage['wind']
	altitude = sunAltitude(hour)
	shortwave = 0.0
	if altitude > 0 and stage['sun'] > 0:
		shortwave = 800.0 * math.sin(math.radians(altitude)) ** 0.9 * clearSky(stage['low'], stage['mid'], stage['high']) * stage['sun']
	return Weather(
		air=stage['air'], dewPoint=stage['dew'], cloudLow=low, cloudMid=mid, cloudHigh=high, wind=wind,
		surface=stage['surface'] if stage['measured'] else None, shortwave=shortwave, sunAltitude=altitude,
		rain=stage['rain'] if stage['rain'] > 0 else None, snowfall=None,
	)


# -- the model at the weatherfeed's cadence --

@dataclass
class Result:
	hour: float
	state: object
	weather: Weather
	cond: object
	mode: str
	glass: tuple      # (dew, dewFreeze, ice) sent to GlassEffect, as cardCoat does for `dew: auto, ice: auto`
	rain: float       # 0..1 for the glass rain layer


def minutesAt(hour: float) -> int:
	return int(round((max(START, min(END, float(hour))) - START) * 60.0))


def glassAmounts(mode: str, state) -> tuple:
	"""The same mapping `glassquick.cardCoat` makes for a card with `dew: auto` and `ice: auto`."""
	water, ice = state.water, state.ice
	dew = freeze = frost = 0.0
	if mode == 'frozen dew' and water > 0.0:
		dew, freeze, frost = AUTO_DEW_MOST * water, ice / water, AUTO_DEW_MOST * ice * FROZEN_DEW_FROST
	elif mode == 'hoar':
		frost = AUTO_ICE_MOST * ice
		dew = AUTO_DEW_MOST * max(0.0, water - ice)      # meltwater shows as wet beads
	elif mode == 'dew':
		dew = AUTO_DEW_MOST * water
	return dew, freeze, frost


def describe(program: list, hour: float, state) -> Result:
	hour = max(START, min(END, float(hour)))
	weather = weatherAt(program, hour)
	cond = M.conditions(weather)
	mode = M.mode(state, cond)
	stage = stageAt(program, hour)
	return Result(hour, state, weather, cond, mode, glassAmounts(mode, state), rainAmount(stage['rain']))


def advance(program: list, hour: float, state=None, fromHour: float = START) -> tuple:
	"""Step `state` by `minutesAt(hour) - minutesAt(fromHour)` minutes, one `dewfrost.step(state, weather, 1)` a minute."""
	state = state if state is not None else State()
	begin, end = minutesAt(fromHour), minutesAt(hour)
	for minute in range(begin, end):
		state = M.step(state, weatherAt(program, START + minute / 60.0), 1.0)
	return state, end


def evaluate(program: list, hour: float, state=None, fromHour: float = START) -> Result:
	state, _ = advance(program, hour, state, fromHour)
	return describe(program, hour, state)


# -- what the readout and the card say --

def modeLabel(mode: str) -> str:
	return {'dew': 'dew', 'hoar': 'hoar frost', 'frozen dew': 'frozen dew', 'black frost': 'black frost  ·  nothing drawn',
	        'none': 'nothing on the glass'}.get(mode, mode)


def _fmt(value) -> str:
	if value is None:
		return 'None'
	if isinstance(value, (int, float)):
		return f'{value:g}'
	return str(value)


def readoutText(result: Result) -> str:
	"""The model's answer with the fields of the `LEVITY_DEW_LOG` line: raw inputs, surface, points, verdict, why, accumulator."""
	w, c, s = result.weather, result.cond, result.state
	raw = ' '.join(f'{name}={_fmt(getattr(w, name))}' for name in (
		'air', 'humidity', 'dewPoint', 'cloudLow', 'cloudMid', 'cloudHigh', 'cloudCover', 'wind', 'surface', 'shortwave',
		'sunAltitude', 'rain', 'snowfall'))
	surface = 'None' if c.surface is None else f'{c.surface:.1f} {"(estimated)" if c.surfaceEstimated else "(measured)"}'
	deposit = _fmt(round(c.deposit, 2))
	score = _fmt(round(c.frostPoint, 2) if c.frostPoint is not None else None)
	lines = [
		f'clock {clock(result.hour)}   verdict={c.verdict}   mode={result.mode}',
		f'raw       {raw}',
		f'surface   {surface}   dewPoint={_fmt(c.dewPoint)}   frostPoint={score}   cap={_fmt(c.cap)}   sun={c.sun:.2f}',
		f'state     water={s.water:.2f} ice={s.ice:.2f} liquid={s.liquid:.2f} stage={s.stage} frozenFromDew={s.frozenFromDew}'
		f'   verdict={c.verdict} mode={result.mode} deposit={deposit}',
		f'glass     dew={result.glass[0]:.2f} freeze={result.glass[1]:.2f} ice={result.glass[2]:.2f} rain={result.rain:.2f}',
		f'why       {c.reason}',
	]
	return '\n'.join(lines)


def settingsText(program: list, hour: float, scenario: str) -> str:
	"""The current settings as a paste-able `DEFAULTS = {...}` block."""
	data = {'scenario': scenario, 'hour': round(float(hour), 2), 'stages': []}
	for stage in sorted(program, key=lambda row: row['from']):
		row = {'from': round(float(stage['from']), 2)}
		for key in SETTING_KEYS:
			row[key] = stage.get(key, BASE[key])
		if stage.get('missing'):
			row['missing'] = list(stage['missing'])
		data['stages'].append(row)
	return ('# paste over DEFAULTS in src/LevityDash/devtools/dew_playground.py (it becomes the defaults)\n'
	        f'DEFAULTS = {pprint.pformat(data, width=118, sort_dicts=False)}\n')


def parseSettings(text: str) -> tuple:
	"""Read a `DEFAULTS = {...}` block back. Returns `(scenario, hour, program)`; raises ValueError on nonsense."""
	if 'DEFAULTS' not in text:
		raise ValueError('no DEFAULTS = {...} block found')
	start = text.find('DEFAULTS')
	open_at, close_at = text.find('{', start), text.rfind('}')
	if open_at < 0 or close_at < open_at:
		raise ValueError('no {...} after DEFAULTS')
	try:
		data = ast.literal_eval(text[open_at:close_at + 1])
	except (SyntaxError, ValueError) as error:
		raise ValueError(f'DEFAULTS is not a plain Python dict: {error}') from None
	if not isinstance(data, dict):
		raise ValueError('DEFAULTS is not a dict')
	scenario = str(data.get('scenario') or '')
	try:
		hour = max(START, min(END, float(data.get('hour', START))))
	except (TypeError, ValueError):
		hour = START
	program = normalizeProgram(data.get('stages'))
	return scenario, hour, program


# -- the sky the card sits on --

def skyPicture(kind: str, w: int, h: int, path: Path):
	"""The ground the card refracts: a starry night, a bright day, or a grey overcast day."""
	import numpy as np

	y, x = np.mgrid[0:h, 0:w].astype(np.float32)
	u, v = x / w, y / h
	if kind == 'night':
		img = np.stack([0.04 + 0.05 * v, 0.06 + 0.08 * v, 0.16 + 0.20 * v], -1)
		rng = np.random.default_rng(5)
		for _ in range(500):
			img[int(rng.integers(0, h)), int(rng.integers(0, w))] += 0.4 + 0.6 * rng.random()
		img += np.exp(-((x - w * 0.8) ** 2 + (y - h * 0.3) ** 2) / (2 * 60 ** 2))[..., None] * np.array([1.0, 0.9, 0.7], np.float32) * 0.9
	elif kind == 'overcast':
		img = np.stack([0.46 + 0.16 * v, 0.51 + 0.15 * v, 0.58 + 0.16 * v], -1)
		rng = np.random.default_rng(11)
		for _ in range(30):
			cx, cy, r = rng.random(), rng.random() * 0.9, 0.06 + rng.random() * 0.16
			b = np.exp(-(((u - cx) ** 2) * (w / h) ** 2 + (v - cy) ** 2) / (2 * r * r))[..., None]
			img = img * (1 - 0.45 * b) + np.array([0.72, 0.75, 0.79], np.float32) * 0.45 * b
	else:
		img = np.stack([0.34 + 0.36 * v, 0.52 + 0.30 * v, 0.86 - 0.04 * v], -1)
		rng = np.random.default_rng(7)
		for _ in range(26):
			cx, cy, r = rng.random(), rng.random() * 0.9, 0.05 + rng.random() * 0.13
			b = np.exp(-(((u - cx) ** 2) * (w / h) ** 2 + (v - cy) ** 2) / (2 * r * r))[..., None]
			img = img * (1 - 0.55 * b) + np.array([0.97, 0.95, 0.92], np.float32) * 0.55 * b
		img += np.exp(-((u - 0.86) ** 2 * (w / h) ** 2 + (v - 0.62) ** 2) / (2 * 0.11 ** 2))[..., None] * np.array([1.0, 0.86, 0.62], np.float32) * 0.8
	px = np.ascontiguousarray((np.clip(img, 0, 1) * 255).astype(np.uint8))
	from PySide6.QtGui import QImage
	QImage(px.data, w, h, w * 3, QImage.Format.Format_RGB888).copy().save(str(path))


# -- the window --

def version() -> str:
	try:
		return __import__('subprocess').run(['git', '-C', str(HERE), 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True,
		                                    timeout=5, check=True).stdout.strip()
	except Exception:  # noqa: BLE001 - only a label
		return 'an unknown version'


class Slider(QWidget):
	"""A named slider over a range of floats; `value` is exact, quantised to `step`."""
	changed = Signal(float)
	STEPS = 1000

	def __init__(self, key: str, label: str, low: float, high: float, step: float, unit: str = ''):
		super().__init__()
		self.key, self.low, self.high, self.step = key, float(low), float(high), float(step)
		self.value = self.low
		self._syncing = False
		row = QHBoxLayout(self)
		row.setContentsMargins(0, 0, 0, 0)
		caption = QLabel(f'{label} ({unit})' if unit else label)
		caption.setFixedWidth(196)
		caption.setWordWrap(False)
		self.slider = QSlider(Qt.Orientation.Horizontal)
		self.slider.setRange(0, self.STEPS)
		self.number = QLabel()
		self.number.setFixedWidth(64)
		self.number.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
		for widget in (caption, self.slider, self.number):
			row.addWidget(widget)
		self.slider.valueChanged.connect(self.moved)
		self.set(self.low)

	def moved(self, position: int):
		if self._syncing:
			return
		raw = self.low + (self.high - self.low) * position / self.STEPS
		value = round(round(raw / self.step) * self.step, 4)
		self.value = max(self.low, min(self.high, value))
		self.write()
		self.changed.emit(self.value)

	def set(self, value: float):
		self.value = max(self.low, min(self.high, float(value)))
		self._syncing = True
		self.slider.setValue(round((self.value - self.low) / (self.high - self.low) * self.STEPS))
		self._syncing = False
		self.write()

	def write(self):
		self.number.setText(f'{self.value:g}')


class Playground(QWidget):
	def __init__(self, folder: Path):
		super().__init__()
		self.setWindowTitle('Dew and frost playground')
		self.folder = folder
		self.warnings, self.errors = [], []
		self.playing = False
		self.whole = False
		self._syncing = False
		self._cacheKey = None
		self._state, self._minute = State(), 0
		self._shownStage = None
		self._dayKind = None
		self._textCache = ''
		self.scenario = DEFAULTS['scenario']
		self.hour = float(DEFAULTS['hour'])
		self.program = normalizeProgram(DEFAULTS['stages'])
		self.result = None

		self.skyUrls = {}
		for kind in ('night', 'day', 'overcast'):
			path = folder / f'{kind}.png'
			skyPicture(kind, 1200, 900, path)
			self.skyUrls[kind] = QUrl.fromLocalFile(str(path)).toString()

		self.view = QQuickView()
		self.view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
		self.view.engine().warnings.connect(lambda found: self.warnings.extend(w.toString() for w in found))
		self.view.setSource(QUrl.fromLocalFile(str(QML_DIR / 'dew_playground.qml')))
		if self.view.status() != QQuickView.Status.Ready:
			raise SystemExit('QML errors:\n' + '\n'.join(e.toString() for e in self.view.errors()))
		self.root = self.view.rootObject()
		self.root.setProperty('nightSource', self.skyUrls['night'])
		self.root.setProperty('daySource', self.skyUrls['day'])
		self.root.setProperty('seed', SEED)

		self.playTimer = QTimer(self, interval=33)
		self.playTimer.timeout.connect(self.tick)
		self.build()
		self.reset(quiet=True)

	# -- the layout --

	def build(self):
		panel = QWidget()
		column = QVBoxLayout(panel)
		column.setContentsMargins(14, 10, 14, 12)
		column.setSpacing(6)

		title = QLabel('<b>Dew and frost playground</b>')
		title.setContentsMargins(0, 0, 0, 0)
		column.addWidget(title)
		note = QLabel("The board's own GlassEffect.qml, frost and dew shaders and lib/ui/dewfrost.py, stepped a minute at a time "
		              'as weatherfeed does. A card with dew: auto and ice: auto; the night runs 18:00 → 12:00.')
		note.setWordWrap(True)
		note.setStyleSheet('color: #888;')
		column.addWidget(note)

		self.wholeBox = QCheckBox('Whole window (the glass fills the preview)')
		self.wholeBox.toggled.connect(self.setWhole)
		column.addWidget(self.wholeBox)

		def heading(text, parent=column):
			label = QLabel(f'<b>{text}</b>')
			label.setContentsMargins(0, 8, 0, 0)
			parent.addWidget(label)

		def row(*widgets, parent=column):
			line = QHBoxLayout()
			for widget in widgets:
				line.addWidget(widget)
			parent.addLayout(line)

		def button(text, do):
			made = QPushButton(text)
			made.clicked.connect(lambda: do())
			return made

		heading('Scenarios')
		grid = QGridLayout()
		grid.setHorizontalSpacing(5)
		grid.setVerticalSpacing(5)
		self.scenarioGroup = QButtonGroup(self)
		self.scenarioGroup.setExclusive(True)
		self.scenarioButtons = {}
		for i, (name, info) in enumerate(SCENARIOS.items()):
			made = QPushButton(info['label'])
			made.setCheckable(True)
			made.setToolTip(info['title'])
			made.clicked.connect(lambda checked, name=name: self.loadScenario(name))
			self.scenarioGroup.addButton(made)
			self.scenarioButtons[name] = made
			grid.addWidget(made, i // 2, i % 2)
		column.addLayout(grid)

		heading('Time of night')
		self.clockLabel = QLabel(clock(self.hour))
		self.clockLabel.setMinimumWidth(52)
		self.playButton = button('Play the night', self.togglePlay)
		row(self.clockLabel, self.playButton)
		self.timeSlider = QSlider(Qt.Orientation.Horizontal)
		self.timeSlider.setRange(0, int((END - START) * 60))
		self.timeSlider.setPageStep(60)
		self.timeSlider.setToolTip('18:00 to 12:00 the next day, one step a minute')
		self.timeSlider.valueChanged.connect(self.timeMoved)
		column.addWidget(self.timeSlider)
		column.addWidget(QLabel('18:00 → noon next day · Play crosses the whole night in 45 s'))

		heading('Weather')
		self.sliders = {}
		for key, label, low, high, step, unit in SLIDERS:
			if key == 'surface':
				self.measuredBox = QCheckBox('Use a measured surface temperature (else estimated)')
				self.measuredBox.toggled.connect(lambda on: self.edit('measured', on))
				column.addWidget(self.measuredBox)
			slider = Slider(key, label, low, high, step, unit)
			slider.changed.connect(lambda value, key=key: self.edit(key, value))
			self.sliders[key] = slider
			column.addWidget(slider)
		self.missingBox = QCheckBox('Cloud and wind readings missing (capped at 0.5)')
		self.missingBox.toggled.connect(self.editMissing)
		column.addWidget(self.missingBox)

		heading('Model readout (LEVITY_DEW_LOG fields)')
		self.readout = QPlainTextEdit()
		self.readout.setReadOnly(True)
		self.readout.setFixedHeight(150)
		self.readout.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
		self.readout.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
		self.readout.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
		column.addWidget(self.readout)

		heading('Settings')
		row(button('Copy settings', self.copySettings), button('Apply text', self.applyText), button('Reset', self.reset))
		self.text = QPlainTextEdit()
		self.text.setFixedHeight(170)
		self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
		self.text.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
		column.addWidget(self.text)
		column.addStretch(1)

		scroll = QScrollArea()
		scroll.setWidget(panel)
		scroll.setWidgetResizable(True)
		scroll.setFrameShape(QFrame.Shape.NoFrame)
		scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
		scroll.setMinimumWidth(520)
		self.panel = scroll

		self.container = QWidget.createWindowContainer(self.view, self)
		self.container.setMinimumSize(520, 420)
		split = QSplitter()
		split.addWidget(self.container)
		split.addWidget(scroll)
		split.setStretchFactor(0, 1)
		split.setCollapsible(0, False)
		split.setCollapsible(1, False)
		split.setSizes([960, 540])
		self.split = split

		self.line = QLabel()
		self.line.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
		self.line.setContentsMargins(8, 2, 8, 4)
		layout = QVBoxLayout(self)
		layout.setContentsMargins(0, 0, 0, 0)
		layout.setSpacing(0)
		layout.addWidget(split, 1)
		layout.addWidget(self.line)

	# -- the controls --

	def setWhole(self, on: bool):
		"""Whole-window mode: the card is the whole preview (no card size, margin or radius); default off."""
		self.whole = bool(on)
		blocked = self.wholeBox.blockSignals(True)
		self.wholeBox.setChecked(self.whole)
		self.wholeBox.blockSignals(blocked)
		self.root.setProperty('wholeWindow', self.whole)

	def loadScenario(self, name: str, hour=None):
		self.pause()
		self.scenario = name
		self.program = scenarioProgram(name)
		self.hour = float(SCENARIOS[name]['hour'] if hour is None else hour)
		self._shownStage = None
		self.syncControls()
		self.refresh()
		self.line.setText(SCENARIOS[name]['title'])

	def _setChecked(self, widget, on: bool):
		blocked = widget.blockSignals(True)
		widget.setChecked(bool(on))
		widget.blockSignals(blocked)

	def syncSliders(self):
		stage = stageAt(self.program, self.hour)
		self._syncing = True
		for key, slider in self.sliders.items():
			slider.set(stage.get(key, BASE[key]))
		self._setChecked(self.measuredBox, stage.get('measured', False))
		self._setChecked(self.missingBox, bool(stage.get('missing')))
		self.sliders['surface'].setEnabled(bool(stage.get('measured')))
		self._syncing = False

	def syncControls(self):
		self.syncSliders()
		self._shownStage = stageIndexAt(self.program, self.hour)
		self.timeSlider.blockSignals(True)
		self.timeSlider.setValue(int(round((self.hour - START) * 60)))
		self.timeSlider.blockSignals(False)
		self.clockLabel.setText(clock(self.hour))
		if self.scenario in self.scenarioButtons:
			self._setChecked(self.scenarioButtons[self.scenario], True)
		else:
			self.scenarioGroup.setExclusive(False)
			for button in self.scenarioButtons.values():
				self._setChecked(button, False)
			self.scenarioGroup.setExclusive(True)

	def edit(self, key: str, value):
		if self._syncing:
			return
		stage = stageAt(self.program, self.hour)
		if key in ('low', 'mid', 'high', 'wind') and stage.get('missing'):
			stage['missing'] = []          # a reading that is now given is no longer missing
			self._setChecked(self.missingBox, False)
		stage[key] = bool(value) if key == 'measured' else float(value)
		if key == 'measured':
			self.sliders['surface'].setEnabled(bool(value))
		self.refresh()

	def editMissing(self, on: bool):
		if self._syncing:
			return
		stageAt(self.program, self.hour)['missing'] = ['cloud', 'wind'] if on else []
		self.refresh()

	def timeMoved(self, position: int):
		if self.playing:
			self.pause()
		self.hour = START + position / 60.0
		self._hourChanged()

	def _hourChanged(self):
		self.clockLabel.setText(clock(self.hour))
		index = stageIndexAt(self.program, self.hour)
		if index != self._shownStage:
			self._shownStage = index
			self.syncSliders()
		self.refresh()

	def setHour(self, hour: float):
		self.hour = max(START, min(END, float(hour)))
		self.timeSlider.blockSignals(True)
		self.timeSlider.setValue(int(round((self.hour - START) * 60)))
		self.timeSlider.blockSignals(False)
		self._hourChanged()

	def togglePlay(self):
		if self.playing:
			self.pause()
		else:
			self.play()

	def play(self):
		if self.hour >= END - 0.01:
			self.setHour(START)
		self._playStart = self.hour
		self._playStarted = time.monotonic()
		self._playSpan = PLAY_SECONDS * (END - self._playStart) / (END - START)
		self.playing = True
		self.playButton.setText('Pause')
		self.playTimer.start()

	def pause(self):
		self.playTimer.stop()
		if self.playing:
			self.line.setText(f'Paused at {clock(self.hour)}')
		self.playing = False
		self.playButton.setText('Play the night')

	def tick(self):
		elapsed = time.monotonic() - self._playStarted
		fraction = min(1.0, elapsed / max(self._playSpan, 1e-6))
		self.setHour(self._playStart + fraction * (END - self._playStart))
		if fraction >= 1.0:
			self.pause()
			self.line.setText(f'Played the night to {clock(self.hour)}')

	def reset(self, quiet: bool = False):
		if not quiet:
			self.pause()
		self.scenario = DEFAULTS['scenario']
		self.hour = float(DEFAULTS['hour'])
		self.program = normalizeProgram(DEFAULTS['stages'])
		self._shownStage = None
		self.syncControls()
		self.refresh()
		if not quiet:
			self.line.setText('Reset to DEFAULTS')

	# -- readout, text and the card --

	def settingsText(self) -> str:
		return settingsText(self.program, self.hour, self.scenario)

	def copySettings(self):
		text = self.settingsText()
		QApplication.clipboard().setText(text)
		self.text.setPlainText(text)
		self._textCache = text
		self.line.setText('Copied the settings block; paste it in the chat (or over DEFAULTS in dew_playground.py)')

	def applyText(self):
		try:
			scenario, hour, program = parseSettings(self.text.toPlainText())
		except ValueError as error:
			self.line.setText(f'Could not read the settings: {error}')
			return
		self.pause()
		self.scenario, self.hour, self.program = scenario, hour, program
		self._shownStage = None
		self.syncControls()
		self.refresh()
		self.line.setText('Applied the text block; Reset goes back to the file defaults')

	def scenarioTitle(self) -> str:
		info = SCENARIOS.get(self.scenario)
		return f"{info['title']}   ·   {clock(self.hour)}" if info else f'custom weather   ·   {clock(self.hour)}'

	def refresh(self):
		target = minutesAt(self.hour)
		key = repr(self.program)
		if key != self._cacheKey or target < self._minute:
			self._state, self._minute, self._cacheKey = State(), 0, key
		for minute in range(self._minute, target):
			self._state = M.step(self._state, weatherAt(self.program, START + minute / 60.0), 1.0)
		self._minute = target
		self.result = result = describe(self.program, self.hour, self._state)
		self.readout.setPlainText(readoutText(result))
		text = self.settingsText()
		if text != self._textCache and not self.text.hasFocus():
			self._textCache = text
			self.text.setPlainText(text)
		self.pushQml(result)

	def pushQml(self, result: Result):
		stage = stageAt(self.program, self.hour)
		dayAmount = smooth((sunAltitude(self.hour) + 6.0) / 12.0)
		kind = 'overcast' if ((stage['low'] or 0.0) + (stage['mid'] or 0.0)) / 2.0 >= 50.0 else 'day'
		if kind != self._dayKind:
			self._dayKind = kind
			self.root.setProperty('daySource', self.skyUrls[kind])
		color = QColor(round(142 + 113 * dayAmount), round(164 + 91 * dayAmount), round(204 + 51 * dayAmount))
		sun = max(0.0, min(1.0, result.cond.sun))
		properties = {
			'dayAmount': dayAmount, 'skyColor': color, 'clock': clock(self.hour), 'note': modeLabel(result.mode),
			'title': self.scenarioTitle(), 'dew': result.glass[0], 'dewFreeze': result.glass[1], 'ice': result.glass[2],
			'dewSun': sun, 'iceSun': sun, 'rain': result.rain,
		}
		for name, value in properties.items():
			self.root.setProperty(name, value)

	def shot(self, path: str) -> bool:
		"""The whole window: the Quick view is a separate window, so its pixels are grabbed and painted in."""
		image = self.grab()
		painter = QPainter(image)
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		painter.drawImage(QRect(self.container.mapTo(self, QPoint(0, 0)), self.container.size()), self.view.grabWindow())
		painter.end()
		return image.save(path, 'PNG')

	def closeEvent(self, event):
		self.playTimer.stop()
		super().closeEvent(event)


# -- checks and entry point --

def pump(app, seconds: float):
	end = time.monotonic() + seconds
	while time.monotonic() < end:
		app.processEvents()
		time.sleep(0.005)


def selftest(window: Playground):
	"""Drives every control once; returns what went wrong and how many things were driven."""
	failed, driven = [], 0

	def check(good, what):
		if not good:
			failed.append(what)

	for name, info in SCENARIOS.items():
		window.scenarioButtons[name].click()
		driven += 1
		QApplication.processEvents()
		result = window.result
		check(window.scenario == name, f'{name}: not selected')
		check(abs(window.hour - info['hour']) < 1e-6, f'{name}: default hour {window.hour}')
		check(result.cond.verdict == info['verdict'], f'{name}: verdict {result.cond.verdict!r}, expected {info["verdict"]!r} ({result.cond.reason})')
		check(result.mode == info['mode'], f'{name}: mode {result.mode!r}, expected {info["mode"]!r}')
		check(window.root.property('clock') == clock(window.hour), f'{name}: card clock {window.root.property("clock")!r}')
		check(abs(float(window.root.property('ice')) - result.glass[2]) < 1e-4, f'{name}: ice on the card does not match the model')
		check(abs(float(window.root.property('dew')) - result.glass[0]) < 1e-4, f'{name}: dew on the card does not match the model')
		check(window.readout.toPlainText().startswith('clock ') and 'why' in window.readout.toPlainText(), f'{name}: readout is empty')

	window.loadScenario('clear-calm')
	window.setHour(START)
	check(window.result.state.water == 0.0, '18:00 does not start with a clear pane')
	window.setHour(29.5)
	check(window.result.mode == 'dew' and window.result.glass[0] > 0.4, 'clear calm night did not bead heavily')
	driven += 2

	window.sliders['wind'].slider.setValue(window.sliders['wind'].slider.maximum())
	QApplication.processEvents()
	check(window.result.cond.verdict == 'none', f'wind slider did not reach the model ({window.result.cond.verdict})')
	window.sliders['wind'].set(0.0)
	window.measuredBox.setChecked(True)
	QApplication.processEvents()
	check(window.result.cond.surfaceEstimated is False, 'measured surface was not used')
	window.sliders['surface'].slider.setValue(window.sliders['surface'].slider.maximum())
	QApplication.processEvents()
	check(window.result.cond.verdict == 'none', 'a warm measured surface still beaded')
	window.measuredBox.setChecked(False)
	window.missingBox.setChecked(True)
	QApplication.processEvents()
	check(window.result.cond.cap == 0.5, f'missing readings did not cap at half ({window.result.cond.cap})')
	window.missingBox.setChecked(False)
	driven += 5

	window.loadScenario('frost-sunrise')
	check(window.result.mode == 'hoar' and window.result.glass[2] > 0.2, 'frost-sunrise did not start frosted')
	window.setHour(32.0)
	check(window.result.mode == 'dew' and window.result.glass[2] == 0.0, 'frost-sunrise did not turn wet by 08:00')
	window.setHour(34.0)
	check(window.result.mode == 'none' and window.result.state.water == 0.0, 'frost-sunrise was not gone by 10:00')
	driven += 1

	window.loadScenario('clear-calm')
	window.setHour(START)
	window.playButton.click()
	app = QApplication.instance()
	pump(app, 0.6)
	check(window.playing and window.hour > START, 'Play did not advance the night')
	window.playButton.click()
	check(not window.playing, 'Pause did not stop the night')
	driven += 2

	window.wholeBox.setChecked(True)
	QApplication.processEvents()
	card = window.root.findChild(QObject, 'card')
	check(window.root.property('wholeWindow') is True and card is not None, 'whole window toggle did not reach the card')
	if card is not None:
		check(card.property('x') == 0 and card.property('y') == 0, f'whole window card is not at 0,0: {card.property("x")},{card.property("y")}')
		check(abs(card.property('width') - window.root.property('width')) < 1, 'whole window card does not fill the width')
		check(abs(card.property('height') - window.root.property('height')) < 1, 'whole window card does not fill the height')
		check(card.property('radius') == 0, f'whole window card has a radius: {card.property("radius")}')
	window.wholeBox.setChecked(False)
	QApplication.processEvents()
	check(window.root.property('wholeWindow') is False and (card is None or card.property('radius') > 0),
	      'whole window toggle did not go back to a card')
	driven += 2

	window.loadScenario('grey-still')
	window.setHour(31.0)
	text = window.settingsText()
	window.copySettings()
	check(QApplication.clipboard().text() == text, 'Copy settings did not copy the block')
	check("'scenario': 'grey-still'" in text and 'DEFAULTS =' in text, f'copied settings look wrong: {text!r}')
	window.reset()
	check(window.scenario == DEFAULTS['scenario'] and abs(window.hour - DEFAULTS['hour']) < 1e-6, 'Reset did not restore DEFAULTS')
	check(window.settingsText() == settingsText(normalizeProgram(DEFAULTS['stages']), DEFAULTS['hour'], DEFAULTS['scenario']), 'Reset text differs')
	window.text.setPlainText(text)
	window.applyText()
	QApplication.processEvents()
	check(window.scenario == 'grey-still' and abs(window.hour - 31.0) < 1e-6, 'Apply text did not restore the copied settings')
	window.text.setPlainText('not a settings block')
	window.applyText()
	check('Could not read' in window.line.text(), 'bad text did not report an error')
	window.reset()
	driven += 5

	check(not window.view.errors(), 'view.errors() is not empty')
	check(not window.warnings, f'QML warnings: {window.warnings[:5]}')
	check(not window.errors, f'errors: {window.errors[:5]}')
	return failed, driven


def listScenarios() -> int:
	for name, info in SCENARIOS.items():
		result = evaluate(scenarioProgram(name), info['hour'])
		print(f"{name:15s} {clock(info['hour'])}  verdict={result.cond.verdict:11s} mode={result.mode:11s} "
		      f'dew={result.glass[0]:.2f} ice={result.glass[2]:.2f}  {info["label"]}')
	return 0


def main() -> int:
	parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	parser.add_argument('--scenario', choices=list(SCENARIOS), help='scenario to show')
	parser.add_argument('--time', type=float, help='clock hour, 18..36 (e.g. 30 for 06:00)')
	parser.add_argument('--shot', metavar='OUT.png', help='save the whole window once it is drawn, then quit')
	parser.add_argument('--size', default='1500x920', help='window size in logical px (with --shot)')
	parser.add_argument('--whole', action='store_true', help='whole-window glass: the pane fills the preview')
	parser.add_argument('--api', choices=['metal', 'opengl', 'vulkan', 'd3d11'])
	parser.add_argument('--selftest', action='store_true', help='drive every control once and quit')
	parser.add_argument('--list', action='store_true', help='print the scenarios and their verdicts, then quit')
	args = parser.parse_args()
	if args.list:
		return listScenarios()
	if args.api:
		os.environ['QSG_RHI_BACKEND'] = args.api

	# Qt writes to stderr from the render thread, so no Python message handler: the self-test reads stderr from a file instead.
	log = screen = None
	if args.selftest:
		log = tempfile.TemporaryFile('w+')
		screen = os.dup(2)
		os.dup2(log.fileno(), 2)

	app = QApplication(sys.argv[:1])
	headless = bool(args.selftest or args.shot)
	if headless:
		try:   # never take the Dock/front from whoever is at the machine
			from _nofront import accessory
			accessory()
		except Exception:  # noqa: BLE001 - not macOS or the helper moved
			pass
	folder = Path(tempfile.mkdtemp(prefix='dew-playground-'))
	atexit.register(shutil.rmtree, folder, ignore_errors=True)
	raised = []
	sys.excepthook = lambda kind, value, trace: (raised.append(f'{kind.__name__}: {value}'), traceback.print_exception(kind, value, trace))
	window = Playground(folder)
	if args.whole:
		window.setWhole(True)
	try:
		if args.shot:
			w, h = (int(v) for v in args.size.lower().split('x'))
			window.resize(w, h)
		else:
			window.resize(1500, 920)
		if args.scenario:
			window.loadScenario(args.scenario)
		if args.time is not None:
			window.setHour(args.time)
		if headless:   # never open a visible window or take the keyboard from whoever is typing
			window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
			window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
			window.setWindowFlags(window.windowFlags() | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus)
		window.show()

		if args.selftest:
			for _ in range(20):
				QApplication.processEvents()
				time.sleep(0.01)
			failed, driven = selftest(window)
			failed += raised
			os.dup2(screen, 2)
			log.seek(0)
			noisy = [line.rstrip() for line in log if any(word in line.lower() for word in (
				'qml', 'shader', 'qquick', 'qrhi', 'traceback', 'error', 'failed', 'qthread', 'qobject'))]
			failed += noisy[:10]
			for line in failed:
				print(line, file=sys.stderr)
			print(f"selftest {'FAILED' if failed else 'OK'}: {driven} actions, {len(window.warnings)} QML warnings, "
			      f'{len(noisy)} error lines, {len(failed)} failures')
			return 1 if failed else 0

		if args.shot:
			pump(app, 1.2)
			good = window.shot(args.shot) and not window.warnings
			for line in window.warnings + window.errors + raised:
				print(line, file=sys.stderr)
			print('saved', args.shot, '·', clock(window.hour), '·', window.result.mode if window.result else '')
			return 0 if good else 1

		signal.signal(signal.SIGINT, lambda *_: app.quit())
		signal.signal(signal.SIGTERM, lambda *_: app.quit())
		return app.exec()
	finally:
		window.close()


if __name__ == '__main__':
	raise SystemExit(main())
