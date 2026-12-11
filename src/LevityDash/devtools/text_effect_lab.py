#!/usr/bin/env python
"""Dev-only: the text effect lab - one real label, a live control for every `text-effect` setting.

The effects in `lib/ui/text_effect.py` (a sun-cast shadow, emboss, bevel, extrude, gooey letters) have many numbers
that are hard to feel from YAML. This window draws a real `Label` on its own stage and edits it through the label's
own properties, so what you see is what a dashboard gets.

    poetry run python src/LevityDash/devtools/text_effect_lab.py

Left: the preview - the label on a gradient ground (the dusky milk-clock ground by default; the live sky, a light or a
dark ground can be chosen). Right: the controls.

- Text: the text, `now` (a live clock), the font, `wght` and `ROND` (font-axes), `corner`, `tracking` and the colour.
- Effects: a list that stacks, like `text-effect: [goo, bevel, shadow]`; add, remove and reorder. Each entry shows only
  the controls its style reads. A `goo` draws the `bevel` and `shadow` that follow it from its blob.
- Light: a fake sun through a day (`lib/light.override`), the facing direction, the moon or no light, or the real sky.
- Change animation: every style of `lib/ui/value_change.py`, its duration, and a button that changes the value so it plays.
- Presets: the shipped looks from `text-effects.levity` and the `milk-clock` preset, then more in submenus (shadows,
  pressed and raised, extrude, goo liquids, a floating milk). A preset may pick its ground.
- Copy code / Save as write the `text-effect:` (and `font-axes`, `change-animation`) YAML with only what differs from the
  defaults; Save PNG writes the preview at 2x in full colour.

Not a `pyproject` entry point on purpose, like the Studio: an entry point imports `LevityDash` first, which builds the
config object at import time. `_studio_env.prepare()` (below, only when run as a program) points every LevityDash
directory at a throwaway temp dir before that import, so the lab never reads or writes the real config.

⚠️ Two Qt rules this window obeys (both learned in the Studio, see CLAUDE.md): never delete or rebuild a scene item
inside its own event (the preview is rebuilt on a 0 ms timer and Python references are kept), and debounce slider drags
(60 ms; 400 ms or on release for a `goo` with wobble, which rebuilds ten frames a time).
"""
import argparse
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
from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (
	QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox, QFileDialog, QFrame, QGraphicsRectItem,
	QGraphicsView, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QRadioButton,
	QProgressBar, QScrollArea, QSlider, QSplitter, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from LevityDash.devtools._studio_stage import StudioScene, StudioStage, DATA_PRESETS
from LevityDash.lib import facing as facinglib, light as lightlib
from LevityDash.lib.ui import text_effect
from LevityDash.lib.ui.text_effect import DEFAULT_DEPTH, DEFAULT_SOFTNESS, STYLES as EFFECT_STYLES
from LevityDash.lib.ui.value_change import STYLES as CHANGE_STYLES, ChangeSpec, defaultDuration
from LevityDash.lib.ui.colors import backdrop as backdroplib
from LevityDash.lib.ui.colors.color import Color
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Label import Label
from LevityDash.lib.ui.frontends.PySide import texteffect as fx
from LevityDash.lib.ui.fonts import defaultFont
from LevityDash.lib.ui.font_axes import FontAxes

#: The preview's real size in pixels (Save PNG writes it at twice this).
STAGE = (760, 440)
#: How long input must be quiet before the label is rebuilt.
SETTLE_MS = 60
#: A `goo` with wobble builds ten frames a time: wait longer, and only on release while dragging.
GOO_SETTLE_MS = 400

#: The styles the list can add, in the order the docs list them.
STYLES = tuple(s for s in EFFECT_STYLES if s != 'none')

#: Grounds: the dusky one is `docs/design-references/milk-clock.levity`.
GROUNDS = {
	'dusk':  {'gradient': {0.0: '#2b3a55', 1.0: '#5b6f8f'}, 'angle': 170},
	'light': {'gradient': {0.0: '#dbe1ea', 1.0: '#a9b6c9'}, 'angle': 170},
	'dark':  {'gradient': {0.0: '#0c1018', 1.0: '#232b3a'}, 'angle': 170},
}
GROUND_NAMES = (('dusk', 'Dusk'), ('sky', 'Sky'), ('light', 'Light'), ('dark', 'Dark'))

#: The shipped looks (`text-effects.levity`'s cells and the `milk-clock` preset), then more to start from.
PRESETS = {
	'Plain text': {'text': '72°', 'effects': []},
	'Shadow (sun)': {'text': '72°', 'effects': [{'style': 'shadow'}]},
	'Shadow, low sun': {'text': '72°', 'effects': [{'style': 'shadow', 'depth': 0.1, 'light': 'custom', 'azimuth': 100, 'altitude': 8}]},
	'Emboss': {'text': '72°', 'effects': [{'style': 'emboss'}]},
	'Deboss': {'text': '72°', 'effects': [{'style': 'deboss'}]},
	'Bevel': {'text': '72°', 'effects': [{'style': 'bevel'}]},
	'Extrude': {'text': '72°', 'effects': [{'style': 'extrude'}]},
	'Extrude, sun': {'text': '72°', 'effects': [{'style': 'extrude', 'light': 'sun'}]},
	'Goo': {'text': 'Goo', 'tracking': -0.06, 'effects': [{'style': 'goo', 'spread': 0.02, 'liquidity': 1.0, 'viscosity': 0.7}]},
	'Liquid glass goo': {
		'text': 'Goo', 'tracking': -0.06, 'color': '#7fd0ff',
		'effects': [
			{'style': 'goo', 'spread': 0.02, 'liquidity': 1.0, 'viscosity': 0.7, 'gloss': 0.8, 'shine': 0.6},
			{'style': 'bevel', 'depth': 0.04},
			{'style': 'shadow', 'depth': 0.15, 'softness': 0.08, 'color': '#0c1424'},
		],
	},
	'Milk clock': {   # the live clock on lev (home.levity), plus orbiters to tweak
		'text': '4:30', 'font': 'Allo Variable', 'color': '#fbf7ec', 'tracking': -0.05, 'wght': 800, 'rond': 100, 'corner': 0.05,
		'change': {'style': 'shuffle', 'duration': 0.9},
		'effects': [
			{'style': 'goo', 'spread': 0.012, 'orbit': 0.45},
			{'style': 'bevel', 'depth': 0.04, 'color': '#8f98b0', 'strength': 0.9},
			{'style': 'shadow', 'depth': 0.2, 'softness': 0.09, 'color': '#0c1424'},
		],
	},
	# Shadows
	'Long shadow': {
		'text': '72°', 'font': 'Barlow Condensed', 'wght': 700, 'tracking': 0.0, 'color': '#ffd27a',
		'effects': [{'style': 'shadow', 'depth': 0.3, 'softness': 0.0, 'color': '#3a1d2e', 'light': 'custom', 'azimuth': 135, 'altitude': 6}],
	},
	'Floating card': {
		'text': '72°', 'font': 'Nunito', 'wght': 800, 'tracking': -0.02, 'color': '#ffffff',
		'effects': [{'style': 'shadow', 'depth': 0.12, 'softness': 0.2, 'strength': 0.7, 'color': '#000000', 'light': 'top'}],
	},
	'Hard drop': {
		'text': 'NOW', 'font': 'Barlow Condensed', 'wght': 800, 'tracking': 0.04, 'color': '#ff5fa2',
		'effects': [{'style': 'shadow', 'depth': 0.06, 'softness': 0.0, 'color': '#25f4ee', 'light': 'top-left'}],
	},
	# Pressed and raised
	'Letterpress': {
		'text': '72°', 'font': 'Roboto', 'wght': 700, 'tracking': 0.0, 'color': '#3a4152', 'ground': 'light',
		'effects': [{'style': 'deboss', 'depth': 0.05, 'strength': 1.2}],
	},
	'LCD readout': {
		'text': '12:08', 'font': 'Roboto Mono', 'wght': 500, 'tracking': 0.0, 'color': '#9dffb0',
		'change': {'style': 'roll', 'duration': 0.6},
		'effects': [{'style': 'deboss', 'depth': 0.03, 'strength': 0.8}],
	},
	'Stamped metal': {
		'text': '72°', 'font': 'Barlow Condensed', 'wght': 600, 'tracking': 0.02, 'color': '#b9c2cf',
		'effects': [
			{'style': 'emboss', 'depth': 0.05, 'strength': 1.3},
			{'style': 'shadow', 'depth': 0.05, 'softness': 0.05, 'color': '#0c1018'},
		],
	},
	'Gold bevel': {
		'text': '72°', 'font': 'Nunito', 'wght': 900, 'tracking': -0.02, 'color': '#f2c14e',
		'effects': [
			{'style': 'bevel', 'depth': 0.06, 'color': '#7a4b12', 'strength': 1.4},
			{'style': 'shadow', 'depth': 0.08, 'softness': 0.1, 'color': '#1a0f05'},
		],
	},
	'Soft bevel': {
		'text': '72°', 'font': 'Nunito', 'wght': 800, 'tracking': -0.02, 'color': '#e9eef7',
		'effects': [{'style': 'bevel', 'depth': 0.03, 'strength': 0.6}],
	},
	# Extrude
	'Retro block': {
		'text': '72°', 'font': 'Barlow Condensed', 'wght': 800, 'tracking': 0.02, 'color': '#ffe066',
		'effects': [
			{'style': 'extrude', 'depth': 0.12, 'color': '#d6336c', 'light': 'top-left'},
			{'style': 'shadow', 'depth': 0.18, 'softness': 0.12, 'color': '#120818'},
		],
	},
	'Neon slab': {
		'text': 'HI', 'font': 'Roboto', 'wght': 900, 'tracking': 0.0, 'color': '#25f4ee',
		'effects': [{'style': 'extrude', 'depth': 0.08, 'color': '#5b2bff', 'light': 'top-right'}],
	},
	'Sundial': {
		'text': '72°', 'font': 'Allo Variable', 'wght': 800, 'rond': 100, 'tracking': -0.03, 'color': '#fbf7ec',
		'effects': [
			{'style': 'extrude', 'depth': 0.05, 'light': 'sun'},
			{'style': 'shadow', 'depth': 0.15, 'softness': 0.1, 'color': '#0c1424'},
		],
	},
	# Goo
	'Mercury': {
		'text': '4:30', 'font': 'Allo Variable', 'wght': 800, 'rond': 100, 'tracking': -0.05, 'color': '#c9d1dc', 'ground': 'dark',
		'change': {'style': 'goo', 'duration': 0.9},
		'effects': [
			{'style': 'goo', 'spread': 0.015, 'liquidity': 0.9, 'viscosity': 0.4, 'gloss': 1.6, 'shine': 0.85, 'rim': 0.6, 'relief': 1.2},
			{'style': 'bevel', 'depth': 0.05, 'color': '#4a5363', 'strength': 1.2},
			{'style': 'shadow', 'depth': 0.15, 'softness': 0.07, 'color': '#05070c'},
		],
	},
	'Honey': {
		'text': 'Goo', 'font': 'Nunito', 'wght': 900, 'tracking': -0.06, 'color': '#f2a51e', 'change': {'style': 'goo', 'duration': 1.4},
		'effects': [
			{'style': 'goo', 'spread': 0.02, 'liquidity': 0.8, 'viscosity': 0.9, 'blur': 0.025, 'blurAspect': 2.6,
			 'gloss': 0.9, 'shine': 0.7, 'rim': 0.4},
			{'style': 'bevel', 'depth': 0.05, 'color': '#8a4b00'},
			{'style': 'shadow', 'depth': 0.12, 'softness': 0.08, 'color': '#2a1600'},
		],
	},
	'Chocolate': {
		'text': 'Goo', 'font': 'Nunito', 'wght': 900, 'tracking': -0.06, 'color': '#6b3a22', 'ground': 'light',
		'effects': [
			{'style': 'goo', 'spread': 0.018, 'liquidity': 0.7, 'viscosity': 0.8, 'gloss': 0.6, 'shine': 0.5},
			{'style': 'bevel', 'depth': 0.05, 'color': '#2a1208'},
			{'style': 'shadow', 'depth': 0.14, 'softness': 0.08, 'color': '#0c1424'},
		],
	},
	'Candy': {
		'text': 'Goo', 'font': 'Nunito', 'wght': 900, 'tracking': -0.06, 'color': '#ff7ab6',
		'effects': [
			{'style': 'goo', 'spread': 0.02, 'liquidity': 1.0, 'viscosity': 0.6, 'gloss': 1.2, 'shine': 0.75, 'rim': 0.4},
			{'style': 'bevel', 'depth': 0.04, 'color': '#a3245f'},
			{'style': 'shadow', 'depth': 0.12, 'softness': 0.08, 'color': '#2a0a1c'},
		],
	},
	'Lava lamp': {
		'text': '72°', 'font': 'Nunito', 'wght': 900, 'tracking': -0.06, 'color': '#ff6b3d',
		'effects': [
			{'style': 'goo', 'spread': 0.02, 'liquidity': 0.7, 'viscosity': 0.8, 'gloss': 1.0, 'shine': 0.75, 'rim': 0.6, 'wobble': 0.01, 'wobbleSize': 0.5, 'wobbleSpeed': 0.25, 'core': '#ffd23f', 'coreDepth': 0.14},
			{'style': 'bevel', 'depth': 0.04, 'color': '#8a1c2b'},
			{'style': 'shadow', 'depth': 0.12, 'softness': 0.08, 'color': '#1a0400'},
		],
	},
	'Lava lamp, red': {
		'text': 'Goo', 'font': 'Nunito', 'wght': 900, 'tracking': -0.06, 'color': '#b3122e', 'ground': 'dark',
		'effects': [
			{'style': 'goo', 'spread': 0.022, 'liquidity': 0.8, 'viscosity': 0.8, 'gloss': 0.9, 'shine': 0.6, 'rim': 0.3,
			 'core': '#ff9a3c', 'coreDepth': 0.14, 'wobble': 0.01, 'wobbleSize': 0.5, 'wobbleSpeed': 0.25},
			{'style': 'bevel', 'depth': 0.04, 'color': '#3d0410'},
			{'style': 'shadow', 'depth': 0.12, 'softness': 0.1, 'color': '#0a0004'},
		],
	},
	'Lava lamp, violet': {
		'text': 'Goo', 'font': 'Nunito', 'wght': 900, 'tracking': -0.06, 'color': '#5b1f9e', 'ground': 'dark',
		'effects': [
			{'style': 'goo', 'spread': 0.022, 'liquidity': 0.8, 'viscosity': 0.8, 'gloss': 0.9, 'shine': 0.6, 'rim': 0.3,
			 'core': '#ff7ad9', 'coreDepth': 0.14, 'wobble': 0.01, 'wobbleSize': 0.5, 'wobbleSpeed': 0.25},
			{'style': 'bevel', 'depth': 0.04, 'color': '#1e0638'},
			{'style': 'shadow', 'depth': 0.12, 'softness': 0.1, 'color': '#06010c'},
		],
	},
	'Slime': {
		'text': 'Goo', 'font': 'Nunito', 'wght': 900, 'tracking': -0.06, 'color': '#8ee83a',
		'effects': [
			{'style': 'goo', 'spread': 0.02, 'liquidity': 1.0, 'viscosity': 0.5, 'gloss': 1.3, 'shine': 0.8, 'rim': 0.4, 'wobble': 0.008, 'wobbleSize': 0.4, 'wobbleSpeed': 0.4},
			{'style': 'bevel', 'depth': 0.04, 'color': '#2c6b12'},
			{'style': 'shadow', 'depth': 0.12, 'softness': 0.08, 'color': '#0a1a08'},
		],
	},
	'Bubble letters': {
		'text': 'Pop', 'font': 'Nunito', 'wght': 900, 'tracking': -0.06, 'color': '#7fd0ff',
		'effects': [
			{'style': 'goo', 'spread': 0.03, 'liquidity': 1.0, 'viscosity': 0.9, 'gloss': 1.1, 'shine': 0.75, 'rim': 0.4, 'relief': 1.0},
			{'style': 'bevel', 'depth': 0.04, 'color': '#1f4f8a'},
			{'style': 'shadow', 'depth': 0.12, 'softness': 0.08, 'color': '#0c1424'},
		],
	},
	'Caramel': {
		'text': 'Goo', 'font': 'Nunito', 'wght': 900, 'tracking': -0.06, 'color': '#d98a3a', 'change': {'style': 'goo', 'duration': 1.2},
		'effects': [
			{'style': 'goo', 'spread': 0.02, 'liquidity': 1.0, 'viscosity': 0.85, 'gloss': 1.1, 'shine': 0.7, 'rim': 0.4},
			{'style': 'bevel', 'depth': 0.04, 'color': '#6e3510'},
			{'style': 'shadow', 'depth': 0.12, 'softness': 0.08, 'color': '#241004'},
		],
	},
	'Maple syrup': {
		'text': 'Goo', 'font': 'Nunito', 'wght': 900, 'tracking': -0.06, 'color': '#b5541c',
		'effects': [
			{'style': 'goo', 'spread': 0.02, 'liquidity': 1.0, 'viscosity': 0.9, 'gloss': 1.4, 'shine': 0.8, 'rim': 0.6, 'blur': 0.02, 'blurAspect': 2.2},
			{'style': 'bevel', 'depth': 0.04, 'color': '#4a1a05'},
			{'style': 'shadow', 'depth': 0.12, 'softness': 0.08, 'color': '#1a0802'},
		],
	},
	'Cherry syrup': {
		'text': 'Goo', 'font': 'Nunito', 'wght': 900, 'tracking': -0.06, 'color': '#e0243f',
		'effects': [
			{'style': 'goo', 'spread': 0.02, 'liquidity': 1.0, 'viscosity': 0.6, 'gloss': 1.4, 'shine': 0.8, 'rim': 0.5},
			{'style': 'bevel', 'depth': 0.04, 'color': '#6b0716'},
			{'style': 'shadow', 'depth': 0.12, 'softness': 0.08, 'color': '#22030a'},
		],
	},
	'Grape jelly': {
		'text': 'Goo', 'font': 'Nunito', 'wght': 900, 'tracking': -0.06, 'color': '#7b3fc4',
		'effects': [
			{'style': 'goo', 'spread': 0.02, 'liquidity': 1.0, 'viscosity': 0.8, 'gloss': 1.2, 'shine': 0.75, 'rim': 0.5},
			{'style': 'bevel', 'depth': 0.04, 'color': '#341063'},
			{'style': 'shadow', 'depth': 0.12, 'softness': 0.08, 'color': '#12061f'},
		],
	},
	'Mint': {
		'text': 'Goo', 'font': 'Nunito', 'wght': 900, 'tracking': -0.06, 'color': '#7ff0c8',
		'effects': [
			{'style': 'goo', 'spread': 0.02, 'liquidity': 1.0, 'viscosity': 0.6, 'gloss': 1.1, 'shine': 0.75, 'rim': 0.4},
			{'style': 'bevel', 'depth': 0.04, 'color': '#1f7a5c'},
			{'style': 'shadow', 'depth': 0.12, 'softness': 0.08, 'color': '#06201a'},
		],
	},
	'Blue raspberry': {
		'text': 'Goo', 'font': 'Nunito', 'wght': 900, 'tracking': -0.06, 'color': '#2fa8ff',
		'effects': [
			{'style': 'goo', 'spread': 0.02, 'liquidity': 1.0, 'viscosity': 0.6, 'gloss': 1.3, 'shine': 0.8, 'rim': 0.4},
			{'style': 'bevel', 'depth': 0.04, 'color': '#0b3f8a'},
			{'style': 'shadow', 'depth': 0.12, 'softness': 0.08, 'color': '#04122a'},
		],
	},
	'Molten gold': {
		'text': 'Goo', 'font': 'Nunito', 'wght': 900, 'tracking': -0.06, 'color': '#f2c14e', 'ground': 'dark',
		'effects': [
			{'style': 'goo', 'spread': 0.02, 'liquidity': 0.9, 'viscosity': 0.4, 'gloss': 1.8, 'shine': 0.85, 'rim': 0.8, 'relief': 1.3},
			{'style': 'bevel', 'depth': 0.04, 'color': '#7a4b12'},
			{'style': 'shadow', 'depth': 0.12, 'softness': 0.08, 'color': '#1a0f05'},
		],
	},
	'Ink': {
		'text': 'Goo', 'font': 'Nunito', 'wght': 900, 'tracking': -0.06, 'color': '#1b2340', 'ground': 'light',
		'effects': [
			{'style': 'goo', 'spread': 0.02, 'liquidity': 1.0, 'viscosity': 0.6, 'gloss': 1.6, 'shine': 0.9, 'rim': 0.7},
			{'style': 'bevel', 'depth': 0.04, 'color': '#05070f'},
			{'style': 'shadow', 'depth': 0.12, 'softness': 0.08, 'color': '#05070f'},
		],
	},
	'Tar': {
		'text': 'Goo', 'font': 'Nunito', 'wght': 900, 'tracking': -0.06, 'color': '#22201e', 'ground': 'light', 'change': {'style': 'goo', 'duration': 1.6},
		'effects': [
			{'style': 'goo', 'spread': 0.02, 'liquidity': 1.0, 'viscosity': 1.0, 'gloss': 1.5, 'shine': 0.9, 'rim': 0.3},
			{'style': 'bevel', 'depth': 0.04, 'color': '#000000'},
			{'style': 'shadow', 'depth': 0.12, 'softness': 0.08, 'color': '#000000'},
		],
	},
	'Matte clay': {
		'text': '4:30', 'font': 'Nunito', 'wght': 900, 'tracking': -0.01, 'color': '#e8b9a0',
		'effects': [
			{'style': 'goo', 'spread': 0.02, 'liquidity': 0.5, 'viscosity': 0.7, 'gloss': 0.3, 'shine': 0.4, 'rim': 0.0, 'ambient': 0.2},
			{'style': 'bevel', 'depth': 0.04, 'color': '#8a5a48'},
			{'style': 'shadow', 'depth': 0.12, 'softness': 0.08, 'color': '#1a0e0a'},
		],
	},
	'Strawberry milk': {
		'text': '4:30', 'color': '#ffc2cf', 'wght': 800, 'tracking': -0.05, 'change': {'style': 'goo', 'duration': 0.9},
		'effects': [
			{'style': 'goo', 'spread': 0.012, 'gloss': 0.2, 'shine': 0.4, 'hover': 0.04},
			{'style': 'bevel', 'depth': 0.05, 'color': '#b8647a'},
			{'style': 'shadow', 'depth': 0.15, 'softness': 0.09, 'color': '#0c1424'},
		],
	},
	'Matcha latte': {
		'text': '4:30', 'color': '#bcd68a', 'wght': 800, 'tracking': -0.05, 'change': {'style': 'goo', 'duration': 0.9},
		'effects': [
			{'style': 'goo', 'spread': 0.016, 'liquidity': 0.8, 'viscosity': 0.8, 'gloss': 0.35, 'shine': 0.35, 'relief': 0.9},
			{'style': 'bevel', 'depth': 0.05, 'color': '#5d7a37'},
			{'style': 'shadow', 'depth': 0.15, 'softness': 0.09, 'color': '#0c1424'},
		],
	},
	'Red enamel': {
		'text': '4:30', 'color': '#d8182b', 'wght': 800, 'tracking': -0.05, 'change': {'style': 'goo', 'duration': 0.9},
		'effects': [
			{'style': 'goo', 'spread': 0.018, 'liquidity': 0.7, 'viscosity': 0.7, 'gloss': 1.4, 'shine': 0.85, 'rim': 0.35},
			{'style': 'bevel', 'depth': 0.05, 'color': '#4d0008'},
			{'style': 'shadow', 'depth': 0.15, 'softness': 0.09, 'color': '#0c1424'},
		],
	},
	'Marshmallow': {
		'text': '4:30', 'color': '#fff1f4', 'wght': 800, 'tracking': -0.05, 'change': {'style': 'goo', 'duration': 0.9},
		'effects': [
			{'style': 'goo', 'spread': 0.028, 'liquidity': 0.4, 'viscosity': 1.0, 'gloss': 0.15, 'shine': 0.2, 'ambient': 0.3, 'relief': 1.3, 'dome': 0.1},
			{'style': 'bevel', 'depth': 0.08, 'color': '#c79aa8'},
			{'style': 'shadow', 'depth': 0.15, 'softness': 0.09, 'color': '#0c1424'},
		],
	},
	'Floating milk': {
		'text': '4:30', 'color': '#fbf7ec', 'tracking': -0.05, 'wght': 800, 'rond': 100, 'corner': 0.05,
		'change': {'style': 'goo', 'duration': 0.9},
		'effects': [
			{'style': 'goo', 'spread': 0.012, 'hover': 0.04, 'hoverPeriod': 6.0},
			{'style': 'bevel', 'depth': 0.04, 'color': '#8f98b0', 'strength': 0.9},
			{'style': 'shadow', 'depth': 0.2, 'softness': 0.09, 'color': '#0c1424'},
		],
	},
}

#: How the Presets menu groups them (a preset left out here goes under "More").
PRESET_MENU = (
	('Shipped', ('Plain text', 'Shadow (sun)', 'Shadow, low sun', 'Emboss', 'Deboss', 'Bevel', 'Extrude', 'Extrude, sun', 'Goo', 'Liquid glass goo', 'Milk clock')),
	('Shadows', ('Long shadow', 'Floating card', 'Hard drop')),
	('Pressed and raised', ('Letterpress', 'LCD readout', 'Stamped metal', 'Gold bevel', 'Soft bevel')),
	('Extrude', ('Retro block', 'Neon slab', 'Sundial')),
	('Goo', ('Mercury', 'Honey', 'Chocolate', 'Candy', 'Caramel', 'Maple syrup', 'Cherry syrup', 'Grape jelly', 'Mint', 'Blue raspberry',
	         'Molten gold', 'Ink', 'Tar', 'Lava lamp', 'Lava lamp, red', 'Lava lamp, violet', 'Slime', 'Bubble letters', 'Matte clay', 'Floating milk',
	         'Strawberry milk', 'Matcha latte', 'Red enamel', 'Marshmallow')),
)

#: A short list the change-value button cycles through.
VALUES = ('4:30', '7:05', '11:40', '2:15', '9:58')


# Section: helpers

def _default_row(style: str) -> dict:
	"""One effect entry, with only what the style's controls start from."""
	row = {'style': style, 'depth': DEFAULT_DEPTH[style], 'softness': DEFAULT_SOFTNESS, 'strength': 1.0,
	       'color': None, 'light': 'sun', 'azimuth': 100, 'altitude': 8,
	       'wobble': 0.0, 'wobbleSpeed': 0.0, 'wobbleSize': 0.3, 'edge': 0.5, 'erode': 0.03, 'cut': 0.0, 'range': 0.0, 'blur': 0.0,
	       'spread': DEFAULT_DEPTH['goo'] if style == 'goo' else 0.0, 'liquidity': 0.5, 'viscosity': 0.5,
	       'blurShape': 'gaussian', 'blurAspect': 1.0, 'smooth': 0.0,
	       'model': 'field', 'merge': 0.0, 'round': 0.0, 'finishCut': 0.5, 'finishRange': 0.04, 'supersample': 2,
	       'shading': 'surface', 'gloss': 0.0, 'shine': 0.6, 'rim': 0.0, 'ambient': 0.0, 'dome': 0.0, 'relief': 0.6, 'wobbleFrames': 10, 'hover': 0.0, 'hoverPeriod': 6.0,
	       'core': None, 'coreDepth': 0.14, 'coreAmount': 1.0,
	       'orbit': 0.0, 'orbitTop': 15.0, 'orbitBottom': 60.0, 'orbitRadius': 0.0,
	       'tone': None, 'shade': 0.0, 'cast': 0.0, 'castSoftness': 0.08, 'castColor': None, 'castStrength': 1.0}
	return row


def _light_value(style: str, row: dict):
	"""The `light` a dashboard should hold for the row, or None for the style's own default."""
	choice = row.get('light')
	if choice == 'custom':
		return {'azimuth': round(float(row.get('azimuth', 100)), 1), 'altitude': round(float(row.get('altitude', 8)), 1)}
	if choice in (None, 'sun'):
		return None   # every style follows the sun unless told otherwise
	return choice  # top, top-left, top-right


def _effect(row: dict) -> 'text_effect.TextEffect':
	style = row['style']
	kwargs = {'depth': round(float(row.get('depth', DEFAULT_DEPTH[style])), 4)}
	if style == 'shadow':
		kwargs['softness'] = round(float(row.get('softness', DEFAULT_SOFTNESS)), 4)
	if abs(float(row.get('strength', 1.0)) - 1.0) > 1e-9:
		kwargs['strength'] = round(float(row['strength']), 3)
	if float(row.get('spread', 0.0)):
		kwargs['spread'] = round(float(row['spread']), 4)
	if row.get('color'):
		kwargs['color'] = row['color']
	if (light := _light_value(style, row)) is not None:
		kwargs['light'] = light
	if style == 'goo':
		spread = round(float(row.get('spread') or row.get('depth') or DEFAULT_DEPTH['goo']), 4)
		kwargs['depth'] = kwargs['spread'] = spread
		kwargs['edge'] = round(float(row.get('edge', 0.5)), 3)
		kwargs['erode'] = round(float(row.get('erode', 0.03)), 4)
		for key in ('cut', 'range'):                     # 0 is "auto": follow liquidity / viscosity
			if float(row.get(key) or 0.0) > 0:
				kwargs[key] = round(float(row[key]), 3)
		kwargs['blur'] = round(float(row.get('blur', 0.0)), 4)
		kwargs['liquidity'] = round(float(row.get('liquidity', 0.5)), 3)
		kwargs['viscosity'] = round(float(row.get('viscosity', 0.5)), 3)
		kwargs['blurShape'] = row.get('blurShape', 'gaussian')
		kwargs['blurAspect'] = round(float(row.get('blurAspect', 1.0)), 3)
		kwargs['smooth'] = round(float(row.get('smooth', 0.0)), 4)
		kwargs['wobble'] = round(float(row.get('wobble', 0.0)), 4)
		kwargs['wobbleSize'] = round(float(row.get('wobbleSize', 0.3)), 4)
		kwargs['wobbleSpeed'] = round(float(row.get('wobbleSpeed', 0.0)), 2)
		kwargs['model'] = row.get('model', 'field')
		kwargs['shading'] = row.get('shading', 'surface')
		for key in ('merge', 'round', 'dome'):           # 0 is "auto": follow liquidity / viscosity / the bevel
			if float(row.get(key) or 0.0) > 0:
				kwargs[key] = round(float(row[key]), 4)
		for key, default in (('finishCut', 0.5), ('finishRange', 0.04), ('gloss', 0.0), ('shine', 0.6), ('rim', 0.0), ('ambient', 0.0), ('relief', 0.6)):
			kwargs[key] = round(float(row.get(key, default)), 3)
		kwargs['finishRange'] = max(0.005, kwargs['finishRange'])
		kwargs['relief'] = max(0.05, kwargs['relief'])
		kwargs['supersample'] = int(round(float(row.get('supersample', 2))))
		kwargs['wobbleFrames'] = int(round(float(row.get('wobbleFrames', 10))))
		kwargs['hover'] = round(float(row.get('hover', 0.0)), 4)
		kwargs['hoverPeriod'] = round(max(1.0, float(row.get('hoverPeriod', 6.0))), 1)
		if row.get('core'):
			kwargs['core'] = row['core']
		kwargs['coreDepth'] = round(max(0.005, float(row.get('coreDepth', 0.14))), 4)
		kwargs['coreAmount'] = round(float(row.get('coreAmount', 1.0)), 3)
		kwargs['orbit'] = round(float(row.get('orbit', 0.0)), 3)
		kwargs['orbitTop'] = round(float(row.get('orbitTop', 15.0)), 1)
		kwargs['orbitBottom'] = round(float(row.get('orbitBottom', 60.0)), 1)
		if float(row.get('orbitRadius') or 0.0) > 0:   # 0 is auto: just over the dot's edge
			kwargs['orbitRadius'] = round(float(row['orbitRadius']), 3)
		if row.get('tone'):                              # the goo's own lighting: unset leaves a bare goo flat, as before
			kwargs['tone'] = row['tone']
		if float(row.get('shade') or 0.0) > 0:
			kwargs['shade'] = round(float(row['shade']), 3)
		if float(row.get('cast') or 0.0) > 0:
			kwargs['cast'] = round(float(row['cast']), 4)
			kwargs['castSoftness'] = round(float(row.get('castSoftness', 0.08)), 4)
			kwargs['castStrength'] = round(float(row.get('castStrength', 1.0)), 3)
			if row.get('castColor'):
				kwargs['castColor'] = row['castColor']
	return text_effect.TextEffect(style, **kwargs)


def _smooth(x: float) -> float:
	x = 0.0 if x < 0 else 1.0 if x > 1 else x
	return x * x * (3 - 2 * x)


def _fake_light(hour: float, body: str) -> lightlib.Light:
	"""A stand-in sun: east at 6, 60 degrees at noon, west at 18 (see `lib/light.py`'s real one)."""
	if body == 'none':
		return lightlib.Light(0.0, 0.0, 0.0, 'none')
	if body == 'moon':
		return lightlib.Light(200.0, 35.0, 0.35, 'moon')
	t = (hour - 6.0) / 12.0
	altitude = 60.0 * math.sin(math.pi * t) if 0.0 <= t <= 1.0 else -20.0
	azimuth = 90.0 + 180.0 * t
	return lightlib.Light(azimuth % 360.0, altitude, _smooth((altitude + 4.0) / 8.0), 'sun')


def _value_label(text: str) -> QLabel:
	label = QLabel(text)
	label.setMinimumWidth(52)
	label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
	font = label.font()
	font.setStyleHint(font.StyleHint.Monospace)
	label.setFont(font)
	return label


def _slider(parent, low: float, high: float, steps: int, value: float) -> QSlider:
	slider = QSlider(Qt.Orientation.Horizontal, parent)
	slider.setRange(0, steps)
	slider.setValue(int(round((float(value) - low) / (high - low) * steps)))
	return slider


# Section: the preview

class PreviewView(QGraphicsView):
	"""The stage on a dark ground, fitted into the window."""

	def __init__(self):
		super().__init__()
		self.setBackgroundBrush(QColor('#080a0e'))
		self.setFrameShape(QFrame.Shape.NoFrame)
		self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing | QPainter.RenderHint.SmoothPixmapTransform)
		self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
		self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
		self.setDragMode(QGraphicsView.DragMode.NoDrag)
		self.setMinimumSize(420, 300)

	def resizeEvent(self, event):
		super().resizeEvent(event)
		self.fit()

	def fit(self):
		scene = self.scene()
		if scene is None:
			return
		self.fitInView(scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)


# Section: one entry of the effects list

class EffectRow(QGroupBox):
	"""The controls one effect entry reads. A style's controls it does not read are not built at all."""

	def __init__(self, lab: 'TextEffectLab', index: int, spec: dict):
		super().__init__(f'Effect {index + 1}')
		self.lab = lab
		self.index = index
		self.spec = spec
		self.fields: dict[str, QWidget] = {}

		outer = QVBoxLayout(self)
		outer.setContentsMargins(8, 6, 8, 8)
		head = QHBoxLayout()
		self.styleBox = QComboBox()
		self.styleBox.addItems(STYLES)
		self.styleBox.setCurrentText(spec['style'])
		self.styleBox.setToolTip('What this entry draws')
		self.styleBox.currentTextChanged.connect(self._styleChanged)
		head.addWidget(self.styleBox, 1)
		for text, tip, slot in (('↑', 'Move up the stack', self._up), ('↓', 'Move down the stack', self._down), ('✕', 'Remove this effect', self._remove)):
			button = QPushButton(text)
			button.setFixedWidth(28)
			button.setToolTip(tip)
			button.clicked.connect(slot)
			head.addWidget(button)
		outer.addLayout(head)

		form = QGridLayout()
		form.setContentsMargins(0, 4, 0, 0)
		form.setHorizontalSpacing(8)
		form.setVerticalSpacing(4)
		outer.addLayout(form)
		row = 0
		style = spec['style']

		if style == 'goo':
			# Every goo setting, grouped as the picture is built: the shape, the finish (blur and its threshold), the
			# surface it is lit as, then the look. Controls the chosen model does not read are left out.
			spec.setdefault('spread', spec.get('depth', DEFAULT_DEPTH[style]))
			field = spec.get('model', 'field') == 'field'
			number = self._number

			def head(text: str):
				nonlocal row
				label = QLabel(f'<b>{text}</b>')
				form.addWidget(label, row, 0, 1, 3)
				row += 1

			def numbers(rows):
				nonlocal row
				for name, key, low, high, steps, digits, auto, tip in rows:
					default = 0.0 if auto else _default_row('goo').get(key, 0.0)
					self.fields[key] = number(form, row, name, key, low, high, steps, spec.get(key, default), digits, tip, auto=auto)
					row += 1

			head('Shape')
			self.fields['model'] = self._choice(form, row, 'model', 'model', ('field', 'ramp'), spec.get('model', 'field'),
			                                    'field: every part of the letters pulls and the pulls add up (metaballs), so parts join only where close; '
			                                    'ramp: the first goo, one ramp from the nearest letter, blurred and cut', rebuild=True)
			row += 1
			numbers((
				('spread', 'spread', 0.0, 0.5, 500, 4, False, 'How far the liquid reaches past the letters, a share of the text height'),
				('liquidity', 'liquidity', 0.0, 1.0, 100, 2, False, 'How readily the letters flow together: 0 stiff, they hug their shapes; 1 runny, they pool across gaps'),
				('viscosity', 'viscosity', 0.0, 1.0, 100, 2, False, 'How thick it is: 0 watery (crisp, thin necks, lively wobble); 1 syrup (round, soft, sluggish)'),
			))
			if field:
				numbers((
					('merge', 'merge', 0.0, 0.3, 300, 3, True, 'How far apart two parts still flow together, a share of the height (they join under about 1.4x this); auto follows liquidity'),
					('round', 'round', 0.0, 0.2, 200, 3, True, 'How much corners round off and necks fill in, a share of the height; auto follows viscosity'),
				))
			numbers((('erode', 'erode', 0.0, 0.3, 300, 3, False, 'The eroded core: how far in from the letters the solid core starts, a share of the height. '
			          'The liquid grows from it, so corners round by this much; the core is laid back over the result so nothing thins away'),))
			if not field:
				numbers((
					('edge', 'edge', 0.0, 1.0, 100, 2, False, 'How hard the glow ramp dies off: 0 melts, 1 cuts'),
					('cut', 'cut', 0.0, 1.0, 100, 2, True, 'Where the ramp and the finish threshold cut (one knob for both in this model); auto follows liquidity'),
					('range', 'range', 0.0, 1.0, 100, 2, True, 'How wide the cut is; auto follows viscosity'),
				))
			head('Finish: blur, then threshold')
			numbers((('blur', 'blur', 0.0, 0.2, 200, 3, 'off' if field else True,
			          'The finish blur, a share of the height; then the picture is cut again. ' + ('0 is off' if field else 'auto follows spread and viscosity')),))
			self.fields['blurShape'] = self._choice(form, row, 'blur shape', 'blurShape', ('box', 'tent', 'gaussian', 'exponential'), spec.get('blurShape', 'gaussian'),
			                                        'The smoothing kernel: box is flat and quick, tent linear, gaussian soft, exponential has long tails so far letters still pull together')
			row += 1
			numbers((('blur aspect', 'blurAspect', 0.25, 4.0, 150, 2, False, 'The blur height over its width: above 1 the liquid pools downward like a drip, below 1 it spreads sideways'),))
			if field:
				numbers((
					('finish cut', 'finishCut', 0.0, 1.0, 100, 2, False, 'Where the threshold after the blur cuts: lower keeps more of the blurred liquid (fatter, more joined), higher less'),
					('finish range', 'finishRange', 0.0, 1.0, 200, 3, False, 'How wide that threshold is: small is a crisp edge, large keeps the blur soft'),
				))
			numbers((
				('smooth', 'smooth', 0.0, 0.2, 200, 3, False, 'A last softening of the edge after the cut, a share of the text height'),
				('supersample', 'supersample', 1.0, 4.0, 3, 0, False, 'Build the picture this many times finer and scale it down, for a clean edge (slower)'),
			))
			head('Surface (lit by the bevel below, or this light)')
			self.fields['shading'] = self._choice(form, row, 'shading', 'shading', ('surface', 'strips'), spec.get('shading', 'surface'),
			                                      'surface: a rounded height field lit with real normals; strips: the flat bevel\'s nested strips')
			row += 1
			self.fields['light'] = self._light(form, row)
			row += 1
			self.customBox = self._customLight(form, row)
			self.customBox.setVisible(spec.get('light') == 'custom')
			row += 1
			numbers((
				('dome', 'dome', 0.0, 0.3, 300, 3, True, 'How far in from the edge the surface curves, a share of the height; auto is the bevel depth'),
				('relief', 'relief', 0.05, 2.0, 195, 2, False, 'How high the dome stands for its width: low is a soft pillow, high a steep, round edge'),
				('gloss', 'gloss', 0.0, 2.0, 200, 2, False, 'The specular highlight: a wet shine where the surface faces between the light and you'),
				('shine', 'shine', 0.0, 1.0, 100, 2, False, 'How tight the highlight is: 0 broad and satin, 1 a pin-point'),
				('rim', 'rim', 0.0, 2.0, 200, 2, False, 'Light at the rounded rim, as a liquid glows at its edge'),
				('ambient', 'ambient', 0.0, 1.0, 100, 2, False, 'Lifts the shaded side'),
			))
			head('Own lighting (shaded side and cast shadow, no stacked bevel or shadow needed)')
			self.fields['tone'] = self._colour(form, row, 'tone', 'tone', 'The colour of the shaded side; empty derives it from the ink (a darker, softer version)', 'from ink')
			row += 1
			numbers((('shade', 'shade', 0.0, 3.0, 300, 2, True, 'How strongly the surface is shaded; auto is 1 once a tone or shade is set'),))
			numbers((
				('cast', 'cast', 0.0, 0.5, 250, 3, 'off', 'The cast shadow\'s depth, a share of the text height; 0 is no shadow. It follows the sun like a stacked shadow'),
				('cast softness', 'castSoftness', 0.0, 0.5, 250, 3, False, 'How blurred the cast shadow is, a share of the text height'),
			))
			self.fields['castColor'] = self._colour(form, row, 'castColor', 'cast color', 'The cast shadow\'s colour; empty is black', 'black')
			row += 1
			numbers((('cast strength', 'castStrength', 0.0, 3.0, 300, 2, False, 'How dark the cast shadow is'),))
			head('Core glow (a lava lamp: the middle toward this colour, the edges keep the ink)')
			self.fields['core'] = self._colour(form, row, 'core', 'core', 'The colour the middle of the liquid glows toward; empty for none', 'none')
			row += 1
			numbers((
				('core depth', 'coreDepth', 0.005, 0.3, 295, 3, False, 'How far in from the edge the core colour is reached, a share of the height: '
				 'small is a thin dark rim, large a slow fade where only thick joins reach the core'),
				('core amount', 'coreAmount', 0.0, 1.0, 100, 2, False, 'How far toward the core colour the middle goes'),
			))
			head('Look')
			numbers((
				('strength', 'strength', 0.0, 1.0, 100, 2, False, 'The blob opacity: below 1 the background shows through'),
				('wobble', 'wobble', 0.0, 0.3, 100, 3, False, 'How far the liquid edge wobbles, a share of the text height (thick liquid wobbles less); the letters stay put'),
				('wobble-size', 'wobbleSize', 0.05, 2.0, 195, 3, False, 'The size of one ripple of the edge, a share of the text height'),
				('wobble-speed', 'wobbleSpeed', 0.0, 4.0, 40, 1, False, 'Ripples a second; 0 holds the edge still (thick liquid moves slower)'),
				('wobble-frames', 'wobbleFrames', 2.0, 30.0, 28, 0, False, 'Pictures in one wobble loop: more is smoother and slower to build'),
				('float', 'hover', 0.0, 0.3, 300, 3, False, 'How high the blob hovers and bobs over its shadow, a share of the height; the shadow stays on the ground'),
				('float period', 'hoverPeriod', 1.0, 30.0, 58, 1, False, 'Seconds for one slow bob up and down'),
			))
			spec.setdefault('orbitTop', 15.0)   # 0 means off for these, so the slider starts from the engine's own periods
			spec.setdefault('orbitBottom', 60.0)
			head('Orbiters (a clock\'s colon: needs a colon in the text, and a goo without wobble or float)')
			numbers((
				('size', 'orbit', 0.0, 1.5, 150, 2, 'off', 'The nodule\'s size, a share of a colon dot\'s radius; 0 turns the orbiters off (0.45 reads well). How hard they merge into the dot is the goo\'s merge and spread above'),
				('radius', 'orbitRadius', 0.0, 4.0, 160, 2, True, 'How far the nodule\'s centre is from the dot\'s, in dot radii; auto sits it just over the dot\'s edge, 1 on the edge, higher and it runs wide, into the digits'),
				('top period', 'orbitTop', 0.0, 60.0, 60, 0, 'off', 'Seconds for the top nodule to go round the top dot (2 to 60); 0 leaves that dot alone'),
				('bottom period', 'orbitBottom', 0.0, 120.0, 120, 0, 'off', 'Seconds for the bottom nodule to go round the bottom dot (2 to 120); 0 leaves that dot alone'),
			))
		else:
			self.fields['depth'] = self._number(form, row, 'depth', 'depth', 0.0, 0.5, 500, spec.get('depth', DEFAULT_DEPTH[style]), 4,
			                                    'How far the effect reaches, a share of the text height')
			row += 1
			if style == 'bevel':
				self.fields['spread'] = self._number(form, row, 'spread', 'spread', 0.0, 0.5, 500, spec.get('spread', 0.0), 4,
				                                        'How large and soft the shading is, a share of the text height')
				row += 1
			if style == 'shadow':
				self.fields['softness'] = self._number(form, row, 'softness', 'softness', 0.0, 0.5, 500, spec.get('softness', DEFAULT_SOFTNESS), 4,
				                                        'How blurred the shadow is, a share of the text height')
				row += 1
			self.fields['strength'] = self._number(form, row, 'strength', 'strength', 0.0, 3.0, 100, spec.get('strength', 1.0), 2,
			                                      'How visible the effect is')
			row += 1
			self.fields['color'] = self._colour(form, row)
			row += 1
			self.fields['light'] = self._light(form, row)
			row += 1
			self.customBox = self._customLight(form, row)
			self.customBox.setVisible(spec.get('light') == 'custom')
			row += 1
		form.setColumnStretch(1, 1)

	# -- controls --

	def _number(self, form: QGridLayout, row: int, name: str, key: str, low: float, high: float, steps: int, value: float, digits: int, tip: str, auto: bool | str = False) -> QSlider:
		label = QLabel(name)
		label.setToolTip(tip)
		slider = _slider(self, low, high, steps, value)
		slider.setToolTip(tip)
		zero = auto if isinstance(auto, str) else 'auto'   # what 0 means: `auto`, or a word such as `off`
		shown = _value_label(zero if auto and not float(value) else f'{float(value):.{digits}f}')

		def moved(i: int):
			number = low + (high - low) * i / steps
			shown.setText(zero if auto and i == 0 else f'{number:.{digits}f}')
			self.spec[key] = number
			self.lab.effectEdited(self.index)

		slider.valueChanged.connect(moved)
		slider.sliderReleased.connect(self.lab.applyNow)
		form.addWidget(label, row, 0)
		form.addWidget(slider, row, 1)
		form.addWidget(shown, row, 2)
		return slider

	def _choice(self, form: QGridLayout, row: int, name: str, key: str, options: tuple, value: str, tip: str, rebuild: bool = False) -> QComboBox:
		label = QLabel(name)
		label.setToolTip(tip)
		box = QComboBox()
		box.addItems(options)
		box.setCurrentText(value)
		box.setToolTip(tip)

		def chosen(text: str):
			self.spec[key] = text
			if rebuild:   # the controls depend on it: build this entry again, outside the combo's own signal
				QTimer.singleShot(0, self.lab._scheduleEffectRebuild)
			self.lab.effectEdited(self.index)

		box.currentTextChanged.connect(chosen)
		form.addWidget(label, row, 0)
		form.addWidget(box, row, 1)
		return box

	def _colour(self, form: QGridLayout, row: int, key: str = 'color', name: str = 'color',
	            tip: str = 'The shadow, the dark side, or the extruded side; empty for the style\'s own', empty: str = 'default') -> QLineEdit:
		label = QLabel(name)
		label.setToolTip(tip)
		edit = QLineEdit(self.spec.get(key) or '')
		edit.setPlaceholderText(empty)
		edit.setToolTip(label.toolTip())

		def edited(text: str):
			value = text.strip()
			if not value:
				self.spec[key] = None
			elif QColor(value).isValid():
				self.spec[key] = value
			else:
				return
			edit.setStyleSheet('')
			self.lab.effectEdited(self.index)

		edit.textEdited.connect(edited)
		picker = QPushButton('Pick…')
		picker.setFixedWidth(52)
		picker.clicked.connect(lambda: self._pickColour(edit, key))
		form.addWidget(label, row, 0)
		form.addWidget(edit, row, 1)
		form.addWidget(picker, row, 2)
		return edit

	def _pickColour(self, edit: QLineEdit, key: str = 'color'):
		start = QColor(edit.text()) if QColor(edit.text()).isValid() else QColor('#000000')
		colour = QColorDialog.getColor(start, self, 'Effect colour')
		if colour.isValid():
			edit.setText(colour.name())
			self.spec[key] = colour.name()
			self.lab.effectEdited(self.index)

	def _light(self, form: QGridLayout, row: int) -> QComboBox:
		label = QLabel('light')
		label.setToolTip('Where the light comes from; sun is the real one, or the fake sun of the Light tab')
		box = QComboBox()
		box.addItems(('sun', 'top', 'top-left', 'top-right', 'custom'))
		box.setCurrentText(self.spec.get('light') or 'sun')
		box.setToolTip(label.toolTip())
		box.currentTextChanged.connect(self._lightChanged)
		form.addWidget(label, row, 0)
		form.addWidget(box, row, 1)
		return box

	def _customLight(self, form: QGridLayout, row: int) -> QWidget:
		box = QWidget()
		grid = QVBoxLayout(box)
		grid.setContentsMargins(0, 0, 0, 0)
		az = _slider(box, 0.0, 360.0, 360, self.spec.get('azimuth', 100))
		alt = _slider(box, 0.0, 90.0, 90, self.spec.get('altitude', 8))
		azShown, altShown = _value_label(f'{self.spec.get("azimuth", 100):.0f}°'), _value_label(f'{self.spec.get("altitude", 8):.0f}°')

		def moved(which: str, low: float, high: float, steps: int, shown: QLabel):
			def change(i: int):
				number = low + (high - low) * i / steps
				shown.setText(f'{number:.0f}°')
				self.spec[which] = number
				self.spec['light'] = 'custom'
				self.lab.effectEdited(self.index)
			return change

		az.valueChanged.connect(moved('azimuth', 0.0, 360.0, 360, azShown))
		alt.valueChanged.connect(moved('altitude', 0.0, 90.0, 90, altShown))
		for slider in (az, alt):
			slider.sliderReleased.connect(self.lab.applyNow)
		for name, slider, shown in (('azimuth', az, azShown), ('altitude', alt, altShown)):
			line = QHBoxLayout()
			line.addWidget(QLabel(name))
			line.addWidget(slider, 1)
			line.addWidget(shown)
			grid.addLayout(line)
		form.addWidget(box, row, 0, 1, 3)
		return box

	def _lightChanged(self, choice: str):
		self.spec['light'] = choice
		self.customBox.setVisible(choice == 'custom')
		self.lab.effectEdited(self.index)

	# -- list actions --

	def _styleChanged(self, style: str):
		self.lab.effectStyleChanged(self.index, style)

	def _up(self):
		self.lab.moveEffect(self.index, -1)

	def _down(self):
		self.lab.moveEffect(self.index, 1)

	def _remove(self):
		self.lab.removeEffect(self.index)


# Section: the window

class TextEffectLab(QWidget):
	"""Preview on the left, every control on the right."""

	def __init__(self):
		super().__init__()
		self.setWindowTitle('Text effect lab')
		self.resize(1300, 880)

		self.state = {
			'text': '4:30', 'font': 'Allo Variable', 'wght': 900, 'rond': 100, 'corner': 0.05, 'tracking': -0.03,
			'color': '#fbf7ec', 'effects': [], 'change': {'style': 'goo', 'duration': 0.9},
			'ground': 'dusk', 'hour': 9.5, 'lightBody': 'sun', 'facing': 180.0,
		}
		self.state['effects'] = [dict(row) for row in PRESETS['Milk clock']['effects']]
		self._facingDefault = facinglib.configuredFacing
		self._chosenGround = self.state['ground']
		self._clock = False
		self._valueIndex = 0
		self._closed = False
		self._rendering = 0
		self._renderStarted = 0.0

		self.view = PreviewView()
		self.scene = StudioScene(self.view)
		self.scene.setSceneRect(QRectF(0, 0, *STAGE))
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
		from statekit.actions import ActionPool
		with self.stage.action_pool:
			self.label = Label(parent=self.stage, geometry={'x': 0, 'y': 0, 'width': 1, 'height': 1, 'fillParent': True},
			                   text=self.state['text'], font=self.state['font'], alignment='Center', color=self.state['color'],
			                   margins=('6%', '6%', '6%', '6%'))
		from LevityDash.lib.ui.frontends.PySide import googpu
		googpu.enable()   # the goo on the GPU where there is OpenGL 4.1 (LEVITY_GOO_GPU=0 keeps it on the CPU)
		self.label.textBox._effectAsync = True   # a still goo is made on a worker; the old picture stays until it lands
		self._lockLabel()

		# Light: a fake sun the light tab pins, and a facing the shadow follows.
		facinglib.configuredFacing = lambda config=None: float(self.state['facing'])

		self.applyTimer = QTimer(self, singleShot=True, interval=SETTLE_MS, timeout=self._applyEffects)
		self.textTimer = QTimer(self, singleShot=True, interval=SETTLE_MS, timeout=self._applyText)
		self.fontTimer = QTimer(self, singleShot=True, interval=SETTLE_MS, timeout=self._applyFont)
		self.rebuildTimer = QTimer(self, singleShot=True, interval=0, timeout=self._rebuildEffectRows)
		self.lightTimer = QTimer(self, singleShot=True, interval=0, timeout=self._refreshLight)
		self.clockTimer = QTimer(self, interval=1000, timeout=self._tickClock)

		self._buildChrome()
		self._drawGround()
		self._syncControls()
		self._rebuildEffectRows()
		self._applyFont()
		self._applyEffects()
		self._applyChange()
		self._refreshLight()
		self._updateLightReadout()
		self.view.fit()

	# -- chrome --

	def _lockLabel(self):
		"""Turn off the dashboard's own drag and resize handles: the lab never edits geometry."""
		flags = self.label.GraphicsItemFlag
		self.label.setFlag(flags.ItemIsMovable, False)
		self.label.setFlag(flags.ItemIsSelectable, False)
		self.label.setFlag(flags.ItemIsFocusable, False)
		self.label.setAcceptHoverEvents(False)
		self.label.resizeHandles.setEnabled(False)
		self.label.resizeHandles.setVisible(False)
		self.label.marginHandles.setEnabled(False)
		self.label.marginHandles.setVisible(False)

	def _buildChrome(self):
		outer = QHBoxLayout(self)
		outer.setContentsMargins(0, 0, 0, 0)
		split = QSplitter(Qt.Orientation.Horizontal)
		outer.addWidget(split)
		split.addWidget(self.view)

		side = QWidget()
		side.setMinimumWidth(430)
		side.setMaximumWidth(560)
		box = QVBoxLayout(side)
		box.setContentsMargins(8, 8, 8, 8)
		box.setSpacing(6)

		bar = QHBoxLayout()
		self.presets = QToolButton()
		self.presets.setText('Presets')
		self.presets.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
		menu = QMenu(self.presets)
		listed = set()
		for group, names in PRESET_MENU:
			sub = menu.addMenu(group)
			for name in names:
				sub.addAction(name, lambda name=name: self.loadPreset(name))
				listed.add(name)
		if rest := [name for name in PRESETS if name not in listed]:
			sub = menu.addMenu('More')
			for name in rest:
				sub.addAction(name, lambda name=name: self.loadPreset(name))
		self.presets.setMenu(menu)
		bar.addWidget(self.presets)
		reset = QPushButton('Reset')
		reset.setToolTip('Back to the milk-clock look')
		reset.clicked.connect(lambda: self.loadPreset('Milk clock'))
		bar.addWidget(reset)
		bar.addStretch(1)
		box.addLayout(bar)
		box.addWidget(self._groundPanel())

		self.tabs = QTabWidget()
		self.tabs.addTab(self._textTab(), 'Text')
		self.tabs.addTab(self._effectsTab(), 'Effects')
		self.tabs.addTab(self._lightTab(), 'Light')
		self.tabs.addTab(self._motionTab(), 'Motion')
		self.tabs.addTab(self._outputTab(), 'Output')
		box.addWidget(self.tabs, 1)

		self.renderBar = QProgressBar(self)
		self.renderBar.setRange(0, 0)
		self.renderBar.setTextVisible(False)
		self.renderBar.setMaximumHeight(8)
		self.renderBar.hide()
		box.addWidget(self.renderBar)
		self.status = QLabel('')
		self.status.setWordWrap(True)
		box.addWidget(self.status)
		split.addWidget(side)
		split.setStretchFactor(0, 1)
		split.setStretchFactor(1, 0)
		split.setSizes([820, 480])

	# -- tabs --

	def _scrolled(self, inner: QWidget) -> QScrollArea:
		area = QScrollArea()
		area.setWidgetResizable(True)
		area.setFrameShape(QFrame.Shape.NoFrame)
		area.setWidget(inner)
		return area

	def _textTab(self) -> QWidget:
		page = QWidget()
		page.setLayout(QVBoxLayout())
		page.layout().setContentsMargins(2, 2, 2, 2)

		group = QGroupBox('Text')
		form = QGridLayout(group)
		self.textEdit = QLineEdit(self.state['text'])
		self.textEdit.setToolTip('The label\'s text; the change animation plays when it changes')
		self.textEdit.textEdited.connect(self._textEdited)
		form.addWidget(QLabel('text'), 0, 0)
		form.addWidget(self.textEdit, 0, 1, 1, 2)
		self.nowCheck = QCheckBox('now (a live clock)')
		self.nowCheck.toggled.connect(self._nowToggled)
		form.addWidget(self.nowCheck, 1, 1, 1, 2)
		self.fontBox = QComboBox()
		self.fontBox.setEditable(True)
		families = ['Allo Variable', 'Barlow Condensed', 'Nunito', 'Roboto', 'Roboto Mono']
		self.fontBox.addItems(families)
		self.fontBox.setCurrentText(self.state['font'])
		self.fontBox.currentTextChanged.connect(self._fontChanged)
		form.addWidget(QLabel('font'), 2, 0)
		form.addWidget(self.fontBox, 2, 1, 1, 2)
		page.layout().addWidget(group)

		group = QGroupBox('Font axes')
		form = QGridLayout(group)
		self.wght = self._labSlider(form, 0, 'wght', 100.0, 900.0, 800, self.state['wght'], 0, 'The font\'s weight axis')
		self.rond = self._labSlider(form, 1, 'ROND', 0.0, 100.0, 100, self.state['rond'], 0, 'The font\'s roundness axis (Allo)')
		self.corner = self._labSlider(form, 2, 'corner', 0.0, 0.1, 100, self.state['corner'], 3, 'Radius every convex corner is rounded to, in em')
		for slider in (self.wght, self.rond, self.corner):
			slider.valueChanged.connect(self._fontEdited)
		page.layout().addWidget(group)

		group = QGroupBox('Shape and colour')
		form = QGridLayout(group)
		self.tracking = self._labSlider(form, 0, 'tracking', -0.1, 0.3, 400, self.state['tracking'], 3, 'Space between letters, in em')
		self.tracking.valueChanged.connect(self._fontEdited)
		self.colourEdit = QLineEdit(self.state['color'])
		self.colourEdit.textEdited.connect(self._colourEdited)
		pick = QPushButton('Pick…')
		pick.clicked.connect(self._pickColour)
		self.swatch = QLabel()
		self.swatch.setFixedSize(22, 18)
		form.addWidget(QLabel('color'), 1, 0)
		form.addWidget(self.colourEdit, 1, 1)
		line = QHBoxLayout()
		line.addWidget(self.swatch)
		line.addWidget(pick)
		line.addStretch(1)
		form.addLayout(line, 1, 2)
		page.layout().addWidget(group)
		page.layout().addStretch(1)
		self._paintSwatch()
		return self._scrolled(page)

	def _effectsTab(self) -> QWidget:
		page = QWidget()
		box = QVBoxLayout(page)
		box.setContentsMargins(2, 2, 2, 2)
		box.setSpacing(6)
		intro = QLabel('The list stacks like `text-effect: [goo, bevel, shadow]`. A `goo` draws the bevel and shadow that follow it from its blob.')
		intro.setWordWrap(True)
		intro.setStyleSheet('color: palette(mid);')
		box.addWidget(intro)

		self.effectsHost = QWidget()
		self.effectsLayout = QVBoxLayout(self.effectsHost)
		self.effectsLayout.setContentsMargins(0, 0, 0, 0)
		self.effectsLayout.setSpacing(6)
		self.effectsLayout.addStretch(1)
		box.addWidget(self.effectsHost, 1)
		self.effectRows: list[EffectRow] = []

		add = QPushButton('+ Add effect')
		add.clicked.connect(lambda: self.addEffect())
		box.addWidget(add, 0, Qt.AlignmentFlag.AlignLeft)
		return page

	def _lightTab(self) -> QWidget:
		page = QWidget()
		box = QVBoxLayout(page)
		box.setContentsMargins(2, 2, 2, 2)
		group = QGroupBox('Light')
		form = QGridLayout(group)

		self.lightMode = QComboBox()
		self.lightMode.addItems(('Sun (time of day)', 'Moon', 'No light', 'Real sky'))
		self.lightMode.setCurrentText('Sun (time of day)')
		self.lightMode.currentTextChanged.connect(self._lightModeChanged)
		form.addWidget(QLabel('source'), 0, 0)
		form.addWidget(self.lightMode, 0, 1, 1, 2)

		self.hour = self._labSlider(form, 1, 'time of day', 0.0, 24.0, 96, self.state['hour'], 2, 'A fake sun swept through a day, so the shadow can be watched')
		self.hour.valueChanged.connect(self._syntheticLightChanged)
		self.facing = self._labSlider(form, 2, 'facing', 0.0, 360.0, 360, self.state['facing'], 0, 'The compass direction the screen looks toward')
		self.facing.valueChanged.connect(self._facingChanged)
		self.lightReadout = QLabel('')
		self.lightReadout.setWordWrap(True)
		self.lightReadout.setStyleSheet('color: palette(mid);')
		form.addWidget(self.lightReadout, 3, 0, 1, 3)
		reset = QPushButton('Reset to the real sky')
		reset.clicked.connect(self._realSky)
		form.addWidget(reset, 4, 0, 1, 3)
		box.addWidget(group)
		hint = QLabel('A shadow follows the light (`lib/light.py`); the other styles are lit from the top left unless they say `light: sun`.')
		hint.setWordWrap(True)
		hint.setStyleSheet('color: palette(mid);')
		box.addWidget(hint)
		box.addStretch(1)
		return self._scrolled(page)

	def _motionTab(self) -> QWidget:
		page = QWidget()
		box = QVBoxLayout(page)
		box.setContentsMargins(2, 2, 2, 2)
		group = QGroupBox('Change animation')
		form = QGridLayout(group)
		self.changeStyle = QComboBox()
		self.changeStyle.addItems(CHANGE_STYLES)
		self.changeStyle.setCurrentText(self.state['change']['style'])
		self.changeStyle.currentTextChanged.connect(self._changeEdited)
		form.addWidget(QLabel('style'), 0, 0)
		form.addWidget(self.changeStyle, 0, 1, 1, 2)
		self.duration = self._labSlider(form, 1, 'duration', 0.1, 2.0, 190, self.state['change']['duration'], 2, 'How long the change takes')
		self.duration.valueChanged.connect(self._changeEdited)
		box.addWidget(group)

		row = QHBoxLayout()
		self.changeButton = QPushButton('Change value')
		self.changeButton.setToolTip('Show the next value so the animation plays')
		self.changeButton.clicked.connect(self.changeValue)
		row.addWidget(self.changeButton)
		self.autoCheck = QCheckBox('every 3 s')
		self.autoCheck.toggled.connect(self._autoChanged)
		row.addWidget(self.autoCheck)
		row.addStretch(1)
		box.addLayout(row)
		self.autoTimer = QTimer(self, interval=3000, timeout=self.changeValue)

		hint = QLabel('A change animation needs the text to change: the button (or `now`) does that. `goo` melts the old text into the new one.')
		hint.setWordWrap(True)
		hint.setStyleSheet('color: palette(mid);')
		box.addWidget(hint)
		box.addStretch(1)
		return self._scrolled(page)

	def _outputTab(self) -> QWidget:
		page = QWidget()
		box = QVBoxLayout(page)
		box.setContentsMargins(2, 2, 2, 2)
		box.setSpacing(6)
		row = QHBoxLayout()
		copy = QPushButton('Copy code')
		copy.setToolTip('The `text-effect` (and `font-axes`, `change-animation`) YAML, only what differs from the defaults')
		copy.clicked.connect(self.copyCode)
		row.addWidget(copy)
		effectOnly = QPushButton('Copy effect')
		effectOnly.setToolTip('Just the `text-effect:` value (orbiters included), to paste into a label of an existing board')
		effectOnly.clicked.connect(self.copyEffect)
		row.addWidget(effectOnly)
		clock = QPushButton('Copy clock item')
		clock.setToolTip("A live-clock item (`format: '%-I:%M'`, no geometry) with this font, effect and change animation, to drop into home.levity")
		clock.clicked.connect(self.copyClockItem)
		row.addWidget(clock)
		save = QPushButton('Save as…')
		save.setToolTip('Write a one-label .levity')
		save.clicked.connect(self.saveAs)
		row.addWidget(save)
		png = QPushButton('Save PNG (2x)')
		png.setToolTip('The preview at twice its size, full colour')
		png.clicked.connect(self.savePng)
		row.addWidget(png)
		row.addStretch(1)
		box.addLayout(row)
		self.previewCode = QLineEdit()
		self.previewCode.setReadOnly(True)
		self.previewCode.setPlaceholderText('the YAML Copy code copies')
		box.addWidget(self.previewCode)
		self.yamlView = QLabel('')
		self.yamlView.setWordWrap(True)
		self.yamlView.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
		self.yamlView.setStyleSheet('font-family: monospace; font-size: 11px; color: palette(text);')
		self.yamlView.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
		scroll = QScrollArea()
		scroll.setWidgetResizable(True)
		scroll.setFrameShape(QFrame.Shape.StyledPanel)
		scroll.setWidget(self.yamlView)
		box.addWidget(scroll, 1)
		return page

	# -- small control helpers --

	def _labSlider(self, form: QGridLayout, row: int, name: str, low: float, high: float, steps: int, value: float, digits: int, tip: str) -> QSlider:
		label = QLabel(name)
		label.setToolTip(tip)
		slider = _slider(self, low, high, steps, value)
		slider.setToolTip(tip)
		shown = _value_label(f'{float(value):.{digits}f}')
		slider.valueChanged.connect(lambda i: shown.setText(f'{low + (high - low) * i / steps:.{digits}f}'))
		slider.sliderReleased.connect(self.applyControl)
		self.sliderValues = getattr(self, 'sliderValues', {})
		self.sliderValues[name] = (shown, low, high, steps, digits)
		form.addWidget(label, row, 0)
		form.addWidget(slider, row, 1)
		form.addWidget(shown, row, 2)
		return slider

	def _syncSliderLabels(self):
		"""The numbers beside the sliders, after a preset set them with their signals blocked."""
		for name, (shown, low, high, steps, digits) in getattr(self, 'sliderValues', {}).items():
			slider = {'wght': 'wght', 'ROND': 'rond', 'corner': 'corner', 'tracking': 'tracking',
			          'time of day': 'hour', 'facing': 'facing', 'duration': 'duration'}[name]
			shown.setText(f'{self._sliderValue(getattr(self, slider), low, high):.{digits}f}')

	def applyControl(self):
		"""A lab slider came up: apply its setting once, now (a goo with wobble only rebuilds here)."""
		self.fontTimer.start(0)
		self.lightTimer.start(0)

	def _sliderValue(self, slider: QSlider, low: float, high: float) -> float:
		return low + (high - low) * slider.value() / slider.maximum()

	# -- state changes: text, font, colour --

	def _delay(self) -> int:
		goo = any(row['style'] == 'goo' and row.get('wobbleSpeed', 0) for row in self.state['effects'])
		return GOO_SETTLE_MS if goo else SETTLE_MS

	def _textEdited(self, text: str):
		self.state['text'] = text
		self.textTimer.start(self._delay())

	def setText(self, text: str):
		"""Set the text from code (a test, or the presets)."""
		self.state['text'] = text
		self.textEdit.setText(text)
		self._applyText()

	def _applyText(self):
		if self._closed or self.label is None:
			return
		self._beginRender('text')
		QTimer.singleShot(0, self._applyTextNow)

	def _applyTextNow(self):
		if self._closed or self.label is None:
			self._endRender()
			return
		# Through the text box's value, the path a reading takes: assigning `label.text` (its StateProperty) also runs
		# the property's after-hook, which builds the path a second time - and the second build ends the change
		# animation the first one just started.
		if self.label.text != self.state['text']:
			self.label.textBox.value = self.state['text']
		self._updateOutput()
		self._endRender('text')

	def _fontEdited(self):
		self.fontTimer.start(self._delay())

	def _fontChanged(self, family: str):
		self.state['font'] = family
		self.fontTimer.start(self._delay())

	def _colourEdited(self, text: str):
		value = text.strip()
		if not QColor(value).isValid():
			self.colourEdit.setStyleSheet('border: 1px solid #c33;')
			return
		self.colourEdit.setStyleSheet('')
		self.state['color'] = value
		self._paintSwatch()
		self.label.color = Color(value)
		self._updateOutput()

	def _pickColour(self):
		start = QColor(self.state['color']) if QColor(self.state['color']).isValid() else QColor('#ffffff')
		colour = QColorDialog.getColor(start, self, 'Text colour')
		if colour.isValid():
			self.colourEdit.setText(colour.name())
			self._colourEdited(colour.name())

	def _paintSwatch(self):
		colour = QColor(self.state['color'])
		self.swatch.setStyleSheet(f'background: {colour.name()}; border: 1px solid #888;')

	def _applyFont(self):
		if self._closed:
			return
		self._beginRender('font')
		QTimer.singleShot(0, self._applyFontNow)

	def _applyFontNow(self):
		if self._closed or self.label is None:
			self._endRender()
			return
		wght = int(round(self._sliderValue(self.wght, 100, 900)))
		rond = int(round(self._sliderValue(self.rond, 0, 100)))
		corner = round(self._sliderValue(self.corner, 0.0, 0.1), 3)
		tracking = round(self._sliderValue(self.tracking, -0.1, 0.3), 3)
		self.state.update(wght=wght, rond=rond, corner=corner, tracking=tracking)
		if self.label.fontFamily != self.state['font']:
			self.label.fontFamily = self.state['font']
		spec = {'wght': wght, 'ROND': rond}
		if corner > 0:
			spec['corner'] = corner
		# A static text has no number, so `font-axes` resolves to its fallback: repeat the settings there, or
		# `wght`, `ROND` and `corner` would not reach a label like this one (`lib/ui/font_axes.py`).
		spec['fallback'] = {k: v for k, v in spec.items()}
		self.label.fontAxes = FontAxes(spec)
		self.label.tracking = tracking
		self._updateOutput()
		self._endRender(f'wght {wght} · ROND {rond}')

	# -- render status --

	def _beginRender(self, message: str) -> None:
		"""Show that a rebuild is running before it blocks the loop, and keep a count for overlapping ones."""
		self._rendering += 1
		self._renderStarted = time.monotonic()
		if hasattr(self, 'renderBar'):
			self.renderBar.show()
			self.status.setText(f'Rendering… {message}')

	def _endRender(self, message: str = '') -> None:
		self._rendering = max(0, self._rendering - 1)
		if self._rendering:
			return
		elapsed = (time.monotonic() - self._renderStarted) * 1000.0
		if hasattr(self, 'renderBar'):
			self.renderBar.hide()
		stamp = datetime.now().strftime('%-I:%M:%S')
		self.status.setText(f'Ready · {message + " · " if message else ""}{elapsed:.0f} ms · {stamp}')

	# -- effects --

	def _scheduleApply(self, delay: int | None = None):
		self.applyTimer.start(self._delay() if delay is None else delay)

	def effectEdited(self, index: int):
		self._scheduleApply(self._delay())

	def applyNow(self):
		"""A slider came up: apply at once (still outside the event, on the 0 ms timer)."""
		self.applyTimer.start(0)

	def _applyEffects(self):
		"""Effects rebuild the label's path (a `goo` with wobble is ten frames), so the busy state paints first."""
		if self._closed or self.label is None:
			return
		self._beginRender('effects')
		QTimer.singleShot(0, self._applyEffectsNow)

	def _applyEffectsNow(self):
		if self._closed or self.label is None:
			self._endRender()
			return
		try:
			effects = tuple(_effect(row) for row in self.state['effects'])
		except (ValueError, KeyError) as error:
			self.renderBar.hide() if hasattr(self, 'renderBar') else None
			self._rendering = max(0, self._rendering - 1)
			self.status.setText(f'{type(error).__name__}: {error}')
			return
		from LevityDash.lib.ui.frontends.PySide import googpu
		googpu.lastTimings.clear()
		self.label.textEffect = effects or None
		summary = ', '.join(e.style for e in effects) or 'none'
		if googpu.lastTimings:
			summary += f' (goo on the GPU, {googpu.lastTimings["total"]:.0f} ms)'
		elif any(e.style == 'goo' for e in effects):
			summary += ' (goo on the CPU)'
		self._updateOutput()
		self._endRender(f'{len(effects)} effect{"s" if len(effects) != 1 else ""}: {summary}')

	def _scheduleEffectRebuild(self):
		self.rebuildTimer.start(0)

	def _rebuildEffectRows(self):
		if self._closed:
			return
		for row in self.effectRows:
			self.effectsLayout.removeWidget(row)
			row.setParent(None)
			row.deleteLater()
		self.effectRows = []
		for index, spec in enumerate(self.state['effects']):
			row = EffectRow(self, index, spec)
			self.effectsLayout.insertWidget(index, row)
			self.effectRows.append(row)

	def addEffect(self, style: str = 'shadow'):
		self.state['effects'].append(_default_row(style))
		self._scheduleEffectRebuild()
		self._scheduleApply(SETTLE_MS)

	def removeEffect(self, index: int):
		if 0 <= index < len(self.state['effects']):
			del self.state['effects'][index]
			self._scheduleEffectRebuild()
			self._scheduleApply(SETTLE_MS)

	def moveEffect(self, index: int, delta: int):
		effects = self.state['effects']
		target = index + delta
		if 0 <= index < len(effects) and 0 <= target < len(effects):
			effects[index], effects[target] = effects[target], effects[index]
			self._scheduleEffectRebuild()
			self._scheduleApply(SETTLE_MS)

	def effectStyleChanged(self, index: int, style: str):
		spec = self.state['effects'][index]
		spec['style'] = style
		spec['depth'] = DEFAULT_DEPTH[style]
		spec.setdefault('softness', DEFAULT_SOFTNESS)
		if spec.get('light') in (None, 'custom'):
			spec['light'] = 'sun'
		self._scheduleEffectRebuild()
		self._scheduleApply(SETTLE_MS)

	# -- light --

	def _lightModeChanged(self, text: str):
		self.state['lightBody'] = {'Sun (time of day)': 'sun', 'Moon': 'moon', 'No light': 'none', 'Real sky': 'real'}[text]
		self.hour.setEnabled(text == 'Sun (time of day)')
		self._refreshLight()
		self._updateOutput()

	def _syntheticLightChanged(self):
		if self.state['lightBody'] == 'real':
			return
		self.lightTimer.start(0)

	def _facingChanged(self):
		value = self._sliderValue(self.facing, 0.0, 360.0)
		self.state['facing'] = value
		self.lightTimer.start(0)

	def _realSky(self):
		self.lightMode.setCurrentText('Real sky')

	def _refreshLight(self):
		"""Pin the fake light (or go back to the sky) and repaint every effect that follows it."""
		if self._closed:
			return
		body = self.state['lightBody']
		if body == 'real':
			lightlib.override(None)
			light = lightlib.current()
		else:
			light = _fake_light(self._sliderValue(self.hour, 0.0, 24.0), body)
			lightlib.override(light)
		self.state['hour'] = self._sliderValue(self.hour, 0.0, 24.0)
		self.state['facing'] = self._sliderValue(self.facing, 0.0, 360.0)
		QTimer.singleShot(0, fx.refreshAll)
		if self.state['ground'] == 'sky':
			self._drawGround(light)
		self._updateLightReadout(light)
		self._updateOutput()

	def _updateLightReadout(self, light=None):
		if self._closed or not hasattr(self, 'lightReadout'):
			return
		light = light or lightlib.current()
		self.lightReadout.setText(f'light: {light.body} · azimuth {light.azimuth:.0f}° · altitude {light.altitude:.0f}° · strength {light.strength:.2f}'
		                          f'   (facing {self.state["facing"]:.0f}°)')

	# -- change animation --

	def _changeEdited(self):
		style = self.changeStyle.currentText()
		duration = round(self._sliderValue(self.duration, 0.1, 2.0), 2)
		self.state['change'] = {'style': style, 'duration': duration}
		self._applyChange()
		self._updateOutput()

	def _applyChange(self):
		if self._closed:
			return
		style, duration = self.state['change']['style'], self.state['change']['duration']
		if style == 'none':
			self.label.changeAnimation = None
		else:
			self.label.changeAnimation = ChangeSpec(style, duration)

	def _autoChanged(self, on: bool):
		if on:
			self.autoTimer.start()
		else:
			self.autoTimer.stop()

	def changeValue(self):
		"""Show another value, so the change animation plays."""
		values = [v for v in VALUES if v != self.state['text']] or list(VALUES)
		self._valueIndex += 1
		self.setText(values[self._valueIndex % len(values)])

	def _nowToggled(self, on: bool):
		self._clock = on
		self.textEdit.setEnabled(not on)
		if on:
			self._tickClock()
			self.clockTimer.start()
		else:
			self.clockTimer.stop()

	def _tickClock(self):
		text = datetime.now().strftime('%-I:%M')
		self.state['text'] = text
		self.textEdit.setText(text)
		if self.label.text != text:
			self.label.textBox.value = text
		self._updateOutput()

	# -- presets --

	def loadPreset(self, name: str):
		# The heavy part paints the busy state first: a preset swaps font, axes and the whole effect stack at once.
		self._beginRender(f'preset {name}')
		QTimer.singleShot(0, lambda: self._loadPresetNow(name))

	def _loadPresetNow(self, name: str):
		if self._closed:
			self._endRender()
			return
		preset = PRESETS[name]
		merged = {'text': '4:30', 'font': 'Allo Variable', 'wght': 900, 'rond': 100, 'corner': 0.05,
		          'tracking': -0.03, 'color': '#fbf7ec', 'change': {'style': 'none', 'duration': defaultDuration('none')}}
		merged.update(preset)
		self.state.update(merged)
		self.state['effects'] = [dict(row) for row in merged['effects']]
		self.nowCheck.blockSignals(True)
		self.nowCheck.setChecked(False)
		self.nowCheck.blockSignals(False)
		self._clock = False
		self.clockTimer.stop()
		self.textEdit.setEnabled(True)
		self._syncControls()
		self.label.color = Color(self.state['color'])   # a preset brings its own ink
		# A preset may ask for the ground it reads on; one that does not goes back to the ground picked by hand.
		self.setGround(preset.get('ground', self._chosenGround), byHand=False)
		self._paintSwatch()
		self._scheduleEffectRebuild()
		self.textTimer.start(0)
		self.fontTimer.start(0)
		self._applyEffects()
		self._applyChange()
		self._endRender(f'preset {name}')

	def _syncControls(self):
		widgets = [self.textEdit, self.fontBox, self.wght, self.rond, self.corner, self.tracking, self.colourEdit,
		           self.changeStyle, self.duration, self.hour, self.facing, self.lightMode]
		for widget in widgets:
			widget.blockSignals(True)
		self.textEdit.setText(self.state['text'])
		self.fontBox.setCurrentText(self.state['font'])
		self.wght.setValue(int(round((self.state['wght'] - 100) / 800 * 800)))
		self.rond.setValue(int(round(self.state['rond'])))
		self.corner.setValue(int(round(self.state['corner'] / 0.1 * 100)))
		self.tracking.setValue(int(round((self.state['tracking'] + 0.1) / 0.4 * 400)))
		self.colourEdit.setText(self.state['color'])
		self.changeStyle.setCurrentText(self.state['change']['style'])
		self.duration.setValue(int(round((self.state['change']['duration'] - 0.1) / 1.9 * 190)))
		self.hour.setValue(int(round(self.state['hour'] / 24 * 96)))
		self.facing.setValue(int(round(self.state['facing'])))
		self.lightMode.setCurrentText({'sun': 'Sun (time of day)', 'moon': 'Moon', 'none': 'No light', 'real': 'Real sky'}[self.state['lightBody']])
		for widget in widgets:
			widget.blockSignals(False)
		self.hour.setEnabled(self.state['lightBody'] == 'sun')
		self._syncSliderLabels()
		self._paintSwatch()
		self._syncGroundButtons()

	# -- ground --

	def _groundPanel(self) -> QGroupBox:
		box = QGroupBox('Ground')
		row = QHBoxLayout(box)
		row.setContentsMargins(8, 4, 8, 4)
		self.groundBox = QButtonGroup(box)
		self.groundButtons = {}
		for name, label in GROUND_NAMES:
			button = QRadioButton(label)
			button.setChecked(name == self.state['ground'])
			button.toggled.connect(lambda on, name=name: self.setGround(name) if on else None)
			self.groundBox.addButton(button)
			self.groundButtons[name] = button
			row.addWidget(button)
		row.addStretch(1)
		return box

	def _groundButtons(self):
		if not hasattr(self, 'groundButtons'):
			return
		for name, button in self.groundButtons.items():
			button.blockSignals(True)
			button.setChecked(name == self.state['ground'])
			button.blockSignals(False)

	def _syncGroundButtons(self):
		self._groundButtons()

	def _drawGround(self, light=None):
		if self.state['ground'] == 'sky':
			elevation = (light.altitude if light is not None else (lightlib.current().altitude if lightlib.current().body == 'sun' else -10.0))
			backdrop = backdroplib.decode('sky', value=elevation)
		else:
			backdrop = backdroplib.decode(GROUNDS[self.state['ground']])
		self.ground.setBrush(backdrop.brush(self.scene.sceneRect()))

	def setGround(self, name: str, byHand: bool = True):
		self.state['ground'] = name
		if byHand:
			self._chosenGround = name
		self._drawGround()
		self._groundButtons()

	# -- output --

	def _labelItem(self) -> dict:
		item = {'type': 'text', 'text': self.state['text']}
		if self.state['font'] and self.state['font'] != defaultFont.family():
			item['font'] = self.state['font']
		if (self.state['wght'], self.state['rond'], self.state['corner']) != (400, 0, 0):
			axes = {'wght': self.state['wght'], 'ROND': self.state['rond']}
			if self.state['corner']:
				axes['corner'] = self.state['corner']
			axes['fallback'] = {k: v for k, v in axes.items()}
			item['font-axes'] = axes
		if self.state['tracking']:
			item['tracking'] = self.state['tracking']
		if self.state['color']:
			item['color'] = self.state['color']
		item['geometry'] = {'x': '6%', 'y': '6%', 'width': '88%', 'height': '88%'}
		if self.state['effects']:
			encoded = [_effect(row).encode() for row in self.state['effects']]
			item['text-effect'] = encoded[0] if len(encoded) == 1 else encoded
		change = self.state['change']
		if change['style'] != 'none':
			item['change-animation'] = ChangeSpec(change['style'], change['duration']).encode()
		return item

	def _background(self):
		if self.state['ground'] == 'sky':
			return 'sky'
		return dict(GROUNDS[self.state['ground']])

	def exportLevity(self) -> str:
		"""The one-label dashboard: the label, its effect, and the ground it was designed on."""
		document = {'background': self._background(), 'items': [self._labelItem()]}
		body = yaml.safe_dump(document, sort_keys=False, allow_unicode=True, default_flow_style=False)
		header = ('# Made with the text effect lab (devtools/text_effect_lab.py).\n'
		          '# Open the file, or paste the item under items:. `font-axes` repeats the axes in `fallback` so a\n'
		          '# static text (no number to map) still gets wght, ROND and corner.\n')
		return header + body

	def _updateOutput(self):
		if self._closed or not hasattr(self, 'yamlView'):
			return
		try:
			text = self.exportLevity()
		except Exception as error:  # noqa: BLE001 - a control mid-edit must not take the window down
			self.yamlView.setText(f'{type(error).__name__}: {error}')
			return
		self.yamlView.setText(text)
		self.yamlView.adjustSize()

	def copyCode(self):
		text = self.exportLevity()
		QApplication.clipboard().setText(text)
		self.status.setText(f'Copied {len(text.splitlines())} lines of YAML to the clipboard')

	def copyEffect(self):
		encoded = [_effect(row).encode() for row in self.state['effects']]
		text = yaml.safe_dump({'text-effect': encoded[0] if len(encoded) == 1 else encoded}, sort_keys=False, allow_unicode=True, default_flow_style=None)
		QApplication.clipboard().setText(text)
		self.status.setText('Copied the text-effect value to the clipboard')

	def copyClockItem(self):
		item = {k: v for k, v in self._labelItem().items() if k not in ('type', 'text', 'geometry')}
		item = {'format': '%-I:%M', **item, 'alignment': 'BottomRight', 'format-hint': '10:00'}
		text = yaml.safe_dump([item], sort_keys=False, allow_unicode=True, default_flow_style=None)
		QApplication.clipboard().setText(text)
		self.status.setText('Copied a clock item to the clipboard (geometry is the board\'s own)')

	def saveAs(self):
		name, _ = QFileDialog.getSaveFileName(self, 'Save the label as', 'text-effect.levity', 'Levity (*.levity)')
		if name:
			Path(name).write_text(self.exportLevity(), encoding='utf-8')
			self.status.setText(f'Saved {name}')

	def grabPreview(self, scale: float = 1.0) -> QImage:
		"""The stage as an image, at `scale` times its size. Full colour, never quantized."""
		rect = self.scene.sceneRect()
		size = QSize(max(1, round(rect.width() * scale)), max(1, round(rect.height() * scale)))
		image = QImage(size, QImage.Format.Format_ARGB32)
		image.fill(QColor('#000000'))
		painter = QPainter(image)
		painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing | QPainter.RenderHint.SmoothPixmapTransform)
		self.scene.render(painter, QRectF(image.rect()), rect)
		painter.end()
		return image

	def savePng(self):
		name, _ = QFileDialog.getSaveFileName(self, 'Save the preview as', 'text-effect.png', 'PNG (*.png)')
		if name:
			image = self.grabPreview(2.0)
			if image.save(name, 'PNG'):
				self.status.setText(f'Saved {name} at {image.width()}x{image.height()} (2x, full colour)')
			else:
				self.status.setText(f'Could not write {name}')

	# -- life --

	def closeEvent(self, event):
		self.shutdown()
		super().closeEvent(event)

	def shutdown(self):
		"""Drop the pinned light and facing and stop the timers (the lab is a one-process tool)."""
		if self._closed:
			return
		self._closed = True
		for timer in (self.applyTimer, self.textTimer, self.fontTimer, self.rebuildTimer, self.lightTimer, self.clockTimer, self.autoTimer):
			timer.stop()
		facinglib.configuredFacing = self._facingDefault
		lightlib.override(None)


# Section: program

def main(argv=None) -> int:
	if 'LEVITY_ORBIT_START_AFTER' not in os.environ:
		fx.ORBIT_START_AFTER = 0.0   # the lab has the CPU to itself: no waiting to bake the orbiters
	parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument('--stage', default='760x440', help='the preview size in pixels (default 760x440)')
	args = parser.parse_args(argv)
	global STAGE
	if 'x' in args.stage:
		w, h = args.stage.lower().split('x', 1)
		STAGE = (max(160, int(w)), max(120, int(h)))
	app = QApplication.instance() or QApplication(sys.argv)
	app.setStyle('Fusion')
	window = TextEffectLab()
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
