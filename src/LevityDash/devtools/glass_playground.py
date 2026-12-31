"""Glass playground (dev only): drag glass cards over a detailed black-and-white ground and tune them live.

	python glass_playground.py [--engine gpu|rust|c|numpy|native] [--state FILE] [--shot out.png] [--merge]

One engine per window: every card in a window is drawn by the same engine, so a window is a fair picture of that engine.
`--engine` picks it (default the best there is: gpu when the GL layer can be made, else rust, c, numpy); native only on
request and only on macOS. The window title and the label at the top of the panel name it, and every card's badge says
the same.
  * gpu: the GPU shader (glass_gpu): liquid and frost, one fragment pass per card, or one smooth-min pass per merged
    group of nearby liquid panes with `--merge` (default off); on a texture of the ground;
  * rust, c, numpy: the CPU face (lib/ui/glass.py) with the kernel lib/native finds. The kernel is chosen by the
    environment of the process (rust: nothing, c: LEVITY_RUST=0, numpy: LEVITY_NATIVE=0), so the child that "Open in..."
    starts gets exactly that, and the window warns when the kernel it got is not the one asked for (Rust not built, say);
  * native (macOS 26 and later, PyObjC): a real `NSGlassEffectView` (or the older `NSVisualEffectView` blur) laid over
    the Qt window. Our sliders and the edge controls do not apply to it and are disabled.
Every parameter of ours is a slider, the bevel's edge has a shape list, width and height sliders (a chamfer: width and
angle), and a curve editor for a custom shape (liquid only: frost has no bevel). The add menu picks only the look.
To compare engines, "Open in..." starts a new window of another engine with the same cards (handed over through a
temporary `--state` JSON file); entries that cannot work here are disabled with the reason as a tooltip.
Drag a card to move it, click to select it, and use the panel on the right. The metrics widget shows the engine's own
numbers: GPU layer fps and paint time, or CPU face times. Needs PySide6 and numpy; Pillow for the ground; PyObjC for
the native engine (`pip install pyobjc-framework-Cocoa`). Loads lib/native and lib/ui/glass.py by path, so no app
config is touched.
"""
import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import fields, replace
from pathlib import Path

import numpy as np
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QPushButton, QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QSlider, QWidget,
                               QVBoxLayout)

def kernelEnv(engine, env=None):
	"""The environment a window of `engine` needs so lib/native picks that kernel: rust nothing, c without Rust, numpy without any native code."""
	env = dict(os.environ if env is None else env)
	if engine in ('rust', 'gpu', 'native'):
		return env
	if engine == 'c':
		env['LEVITY_RUST'] = '0'
		env.pop('LEVITY_NATIVE', None)
	elif engine == 'numpy':
		env['LEVITY_NATIVE'] = '0'
	return env


def _applyEarlyEngine():
	"""A window started by hand with `--engine c|numpy` gets the same kernel a launched child does: the environment is set before lib/native is first asked."""
	if '--engine' in sys.argv:
		i = sys.argv.index('--engine')
		if i + 1 < len(sys.argv):
			os.environ.update(kernelEnv(sys.argv[i + 1]))


_applyEarlyEngine()
sys.path.insert(0, str(Path(__file__).parent))
import glass_checker  # noqa: E402  (loads glass by path, and builds the detailed ground)

glass = glass_checker.load()
from glass_curve_editor import CurveEditor  # noqa: E402

PARAMS = (  # name, low, high, step, tooltip
	('depth', 0.02, 0.5, 0.01, 'bevel width, share of the short side'),
	('bend', 0.0, 1.0, 0.02, 'how hard the rim pulls'),
	('zoom', 0.8, 1.4, 0.01, 'lens magnification over the pane'),
	('dispersion', 0.0, 1.5, 0.02, 'colour split at the rim'),
	('middleDispersion', 0.0, 5.0, 0.1, 'colour split across the flat middle'),
	('saturate', 0.5, 2.5, 0.05, 'colour boost of what shows through'),
	('blur', 0.0, 0.08, 0.002, 'frost'),
	('tintAmount', 0.0, 1.0, 0.02, 'tint strength'),
	('haze', 0.0, 1.0, 0.02, 'grey veil over the middle'),
	('shine', 0.0, 1.5, 0.05, 'rim light'),
	('blurRim', 0.0, 1.0, 0.02, 'GPU: extra blur toward the rim'),
	('blurFalloff', 0.02, 0.5, 0.01, 'GPU: how far in the rim blur and fill rim reach'),
	('fill', 0.0, 1.0, 0.02, 'GPU: fill rim, in the sky colour, away from the light'),
	('vibrancy', 0.0, 1.0, 0.02, 'GPU: richer colour behind, same brightness'),
	('edgeBleed', 0.0, 1.0, 0.02, 'GPU: colour from just outside the pane bleeds into the rim'),
)


EDGE_NAMES = list(glass.EDGES)
EDGE_EXTRA = ['exponent', 'custom']

ENGINES = ('gpu', 'rust', 'c', 'numpy', 'native')
ENGINE_LABELS = {
	'gpu': 'GPU shader',
	'rust': 'CPU · Rust kernel',
	'c': 'CPU · C kernel',
	'numpy': 'CPU · numpy',
	'native': 'native (macOS glass)',
}
#: The looks the add menu offers: name -> (glass spec, squircle, radius).
LOOKS = {
	'apple': ({'style': 'liquid', 'look': 'apple'}, True, 40),
	'apple wide': ({'style': 'liquid', 'look': 'apple', 'depth': .25}, True, 50),
	'apple teal': ({'style': 'liquid', 'look': 'apple', 'tint': (.18, .55, .66), 'tint-amount': .3}, True, 40),
	'round': ({'style': 'liquid', 'look': 'apple'}, False, 60),
	'liquid default': ({'style': 'liquid'}, False, 40),
	'frost': ('frost', False, 40),
}
#: The native looks: name -> (kind, radius, style, tint).
NATIVE_LOOKS = {
	'regular': ('glass', 40, 0, None),
	'clear': ('glass', 40, 1, None),
	'clear r90': ('glass', 90, 1, None),
	'tint teal': ('glass', 40, 0, (.1, .6, .7, .35)),
	'blur hud': ('vev', 40, 'hudWindow', None),
	'blur popover': ('vev', 40, 'popover', None),
}
#: NSVisualEffectMaterial names, looked up on AppKit as NSVisualEffectMaterial + Name (case aside); the integers are only
#: for reading a state file written before materials were names.
NATIVE_MATERIALS = ('titlebar', 'selection', 'menu', 'popover', 'sidebar', 'headerView', 'sheet', 'windowBackground', 'hudWindow',
                    'fullScreenUI', 'toolTip', 'contentBackground', 'underWindowBackground', 'underPageBackground')
NATIVE_MATERIAL_INTS = {3: 'titlebar', 4: 'selection', 5: 'menu', 6: 'popover', 7: 'sidebar', 10: 'headerView', 11: 'sheet',
                        12: 'windowBackground', 13: 'hudWindow', 15: 'fullScreenUI', 17: 'toolTip', 18: 'contentBackground',
                        21: 'underWindowBackground', 22: 'underPageBackground'}
NATIVE_GLASS_STYLES = ('regular', 'clear')  # NSGlassEffectViewStyle: 0, 1
NATIVE_BLENDING = {'behindWindow': 0, 'withinWindow': 1}
NATIVE_STATE = {'followsWindow': 0, 'active': 1, 'inactive': 2}


def appKitConstant(appkit, prefix, name, default=None):
	"""`appkit.<prefix><Name>`, tried as written, then ignoring case (PyObjC spells some `HUDWindow`, `FullScreenUI`); `default` when missing."""
	if appkit is None:
		return default
	exact = getattr(appkit, prefix + name[:1].upper() + name[1:], None)
	if exact is not None:
		return exact
	want = (prefix + name).lower()
	for attr in dir(appkit):
		if attr.lower() == want:
			return getattr(appkit, attr)
	return default


def nativeMaterials(appkit):
	"""(name, value) of every NSVisualEffectMaterial this macOS knows, in list order; names AppKit lacks are skipped."""
	out = []
	for name in NATIVE_MATERIALS:
		value = appKitConstant(appkit, 'NSVisualEffectMaterial', name)
		if value is not None:
			out.append((name, value))
	return out


def glassStyleValue(appkit, style):
	"""NSGlassEffectViewStyle for 0 / 1 (regular / clear): the named constant if AppKit has it, else the integer."""
	name = NATIVE_GLASS_STYLES[1 if style else 0]
	return appKitConstant(appkit, 'NSGlassEffectViewStyle', name, 1 if style else 0)


def nativeToJson(card):
	"""The native settings of a card (any object with these attributes) as plain JSON data."""
	return {'nkind': card.kind, 'radius': card.radius, 'nstyle': card.style, 'tint': list(card.tint) if card.tint else None,
	        'opacity': card.opacity, 'material': card.material, 'blending': card.blending, 'nstate': card.state}


def nativeFromJson(d):
	"""Native settings from a state dict, with defaults for what an older file lacks. Returns kwargs for NativeCard."""
	material = d.get('material') or 'hudWindow'
	nstyle = d.get('nstyle', 0)
	if d.get('nkind') == 'vev' and isinstance(nstyle, int) and 'material' not in d:  # old file: the integer was the material
		material = NATIVE_MATERIAL_INTS.get(nstyle, material)
		nstyle = 0
	blending = d.get('blending', 'withinWindow')
	state = d.get('nstate', 'active')
	return {'kind': d.get('nkind', 'glass'), 'radius': d.get('radius', 40), 'style': int(nstyle),
	        'tint': tuple(d['tint']) if d.get('tint') else None, 'opacity': float(d.get('opacity', 1.0)), 'material': material,
	        'blending': blending if blending in NATIVE_BLENDING else 'withinWindow', 'state': state if state in NATIVE_STATE else 'active'}


def newNativeView(appkit, objc, kind, frame):
	"""A fresh NSGlassEffectView ('glass') or NSVisualEffectView, at `frame`."""
	cls = objc.lookUpClass('NSGlassEffectView' if kind == 'glass' else 'NSVisualEffectView')
	return cls.alloc().initWithFrame_(frame)


def applyNative(view, s, appkit, tintLayer=None):
	"""Put settings `s` (a dict: kind, radius, style, tint, opacity, material, blending, state) on a native view. Returns the
	tint CALayer a blur view uses (NSVisualEffectView has no tint property), to be passed back next time. Each step is guarded:
	an API this macOS lacks logs nothing and leaves the view as it was."""
	def NSColor(rgba):
		return appkit.NSColor.colorWithSRGBRed_green_blue_alpha_(*rgba)
	tint = s.get('tint')
	if s['kind'] == 'glass':
		view.setCornerRadius_(s['radius'])
		view.setStyle_(glassStyleValue(appkit, s['style']))
		view.setTintColor_(NSColor(tint) if tint else None)
	else:
		material = appKitConstant(appkit, 'NSVisualEffectMaterial', s['material'])
		if material is not None:
			view.setMaterial_(material)
		view.setBlendingMode_(NATIVE_BLENDING.get(s['blending'], 1))
		view.setState_(NATIVE_STATE.get(s['state'], 1))
		view.setWantsLayer_(True)
		layer = view.layer()
		layer.setCornerRadius_(s['radius'])
		try:
			if tint:
				if tintLayer is None:
					import objc  # CALayer is loaded with AppKit; no pyobjc-framework-Quartz needed
					tintLayer = objc.lookUpClass('CALayer').layer()
					layer.addSublayer_(tintLayer)
				tintLayer.setFrame_(layer.bounds())
				tintLayer.setCornerRadius_(s['radius'])
				tintLayer.setBackgroundColor_(NSColor(tint).CGColor())
			elif tintLayer is not None:
				tintLayer.setBackgroundColor_(None)
		except Exception:  # an odd layer: the blur still works, only the tint is missing
			tintLayer = None
	view.setAlphaValue_(s.get('opacity', 1.0))
	return tintLayer
STATE_VERSION = 1


def launchCommand(engine, state=None, shot=None, scale=0, script=None, python=None):
	"""(argv, env) that start a new playground window of `engine`; pure, so it can be tested without spawning anything."""
	argv = [python or sys.executable, script or str(Path(__file__).resolve()), '--engine', engine]
	if state:
		argv += ['--state', str(state)]
	if shot:
		argv += ['--shot', str(shot)]
	if scale:
		argv += ['--scale', str(scale)]
	env = kernelEnv(engine)
	if engine == 'rust':
		env.pop('LEVITY_RUST', None)
		env.pop('LEVITY_NATIVE', None)
	return argv, env


def glProbe():
	"""(ok, why): can a core 4.1 GL context be made here? Needs the QApplication."""
	try:
		from PySide6.QtGui import QOffscreenSurface, QOpenGLContext
		context = QOpenGLContext()
		if not context.create():
			return False, 'no OpenGL 4.1 core context can be made on this machine'
		surface = QOffscreenSurface()
		surface.setFormat(context.format())
		surface.create()
		if not context.makeCurrent(surface):
			return False, 'the OpenGL context cannot be made current'
		context.doneCurrent()
		return True, ''
	except Exception as error:  # noqa: BLE001
		return False, f'OpenGL is not usable: {error}'


def availability(gl=(True, '')):
	"""engine -> (usable here, why not). `gl` is `glProbe()`'s answer."""
	out = {'gpu': (gl[0], gl[1])}
	out['rust'] = (importlib.util.find_spec('liquidglass') is not None, 'the liquidglass Rust module is not built (rust/liquidglass)')
	out['c'] = (bool(shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')) or glass.native.backend() == 'c', 'no C compiler for the kernels')
	out['numpy'] = (True, '')
	out['native'] = (sys.platform == 'darwin' and importlib.util.find_spec('objc') is not None, 'native glass needs macOS 26 and PyObjC')
	return {k: (ok, '' if ok else why) for k, (ok, why) in out.items()}


def bestEngine(avail):
	for e in ('gpu', 'rust', 'c', 'numpy'):
		if avail[e][0]:
			return e
	return 'numpy'


def kernelMismatch(engine):
	"""'' when the kernel this process uses is the one `engine` asks for, else a warning."""
	if engine not in ('rust', 'c', 'numpy'):
		return ''
	got = glass.native.backend()
	if got == engine:
		return ''
	return f'Asked for the {engine} kernel but this process got {got}' + (' (the Rust module is not built)' if engine == 'rust' else '')


def _enc(v):
	if isinstance(v, tuple):
		return {'__t': [_enc(x) for x in v]}
	if isinstance(v, list):
		return [_enc(x) for x in v]
	return v


def _dec(v):
	if isinstance(v, dict) and '__t' in v:
		return tuple(_dec(x) for x in v['__t'])
	if isinstance(v, list):
		return [_dec(x) for x in v]
	return v


def styleToJson(style):
	return {f.name: _enc(getattr(style, f.name)) for f in fields(style)}


def styleFromJson(data):
	known = {f.name for f in fields(glass.Glass)}
	return glass.Glass(**{k: _dec(v) for k, v in data.items() if k in known and k != 'rain'})


def badge(p, rect, text, colour):
	"""A small tag in the top left of a card: which renderer draws it."""
	p.save()
	p.setPen(Qt.PenStyle.NoPen)
	p.setBrush(QColor(0, 0, 0, 170))
	p.drawRoundedRect(QRect(6, 6, p.fontMetrics().horizontalAdvance(text) + 14, 18), 4, 4)
	p.setBrush(colour)
	p.drawEllipse(QPoint(14, 15), 3, 3)
	p.setPen(QColor(255, 255, 255))
	p.drawText(22, 19, text)
	p.restore()


class Ground(QWidget):
	"""The ground the cards sit on: painted once to an image, which the glass reads."""

	def __init__(self, w, h, scale):
		super().__init__()
		self.scale = scale
		array = glass_checker.grid(int(w * scale), int(h * scale), 40 * scale, line=2 * scale)
		self.array = array
		self.arrayLo = array.reshape(int(h * scale) // 2, 2, int(w * scale) // 2, 2, 3).mean(axis=(1, 3)).astype(np.float32) if scale % 2 == 0 and scale >= 2 else None
		pixels = np.ascontiguousarray((array * 255 + .5).astype(np.uint8))
		self.image = QImage(pixels.data, pixels.shape[1], pixels.shape[0], pixels.shape[1] * 3, QImage.Format.Format_RGB888).copy()
		self.setFixedSize(w, h)

	def paintEvent(self, e):
		p = QPainter(self)
		p.drawImage(self.rect(), self.image)


_POOL = ThreadPoolExecutor(2, thread_name_prefix='face')


class Bridge(QObject):
	ready = Signal(object, object, float, bool)


BRIDGE = Bridge()
BRIDGE.ready.connect(lambda card, image, ms, low: card.deliver(image, ms, low))


class OurCard(QWidget):
	"""A card of our glass. Its face is rebuilt (at device resolution) after a move, throttled while dragging."""

	def __init__(self, parent, ground, rect, style, name, squircle=True, radius=40):
		super().__init__(parent)
		self.ground, self.style, self.name, self.squircle, self.radius = ground, style, name, squircle, radius
		self.setGeometry(rect)
		self.face = None
		self.press = None
		self.ms = 0.0
		self.busy = self.dirty = False
		self.wantLow = False
		self.selected = False

	def schedule(self, low=True):
		"""Ask for a new face. While dragging it is built at half resolution (a quarter of the pixels) and the full one
		follows on release; a face is built on the worker thread, never on the GUI thread, and only the newest ask is kept."""
		self.wantLow = low
		self.dirty = True
		self.kick()

	def kick(self):
		if self.busy or not self.dirty:
			return
		self.dirty = False
		self.busy = True
		low = self.wantLow and self.ground.arrayLo is not None
		g = self.geometry()
		ratio = self.ground.scale // (2 if low else 1)
		ground = self.ground.arrayLo if low else self.ground.array
		x, y, w, h = (int(round(v * ratio)) for v in (g.x(), g.y(), g.width(), g.height()))
		args = (ground, x, y, w, h, self.radius * ratio, self.style, self.squircle)
		_POOL.submit(self._work, args, low)

	def _work(self, args, low):
		t = time.perf_counter()
		face = glass.render(*args)
		ms = (time.perf_counter() - t) * 1000
		w, h = args[3], args[4]
		rgba = np.ascontiguousarray((np.clip(face, 0, 1) * 255 + .5).astype(np.uint8))
		BRIDGE.ready.emit(self, QImage(rgba.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy(), ms, low)

	def deliver(self, image, ms, low):
		self.busy = False
		self.face, self.ms = image, ms
		self.window().metrics.face(ms)
		self.update()
		if self.window().gl is not None:
			self.window().gl.update()
		self.window().status(f'{self.name}: {ms:.0f} ms ({image.width()}x{image.height()}{", half res while moving" if low else ""}), kernel {glass.native.backend()}')
		self.kick()

	def rebuild(self):
		self.schedule(low=False)

	def paintEvent(self, e):
		p = QPainter(self)
		p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		if self.face is not None and self.window().gl is None:
			p.drawImage(self.rect(), self.face)
		if self.selected:
			p.setPen(QPen(QColor(255, 220, 80), 1, Qt.PenStyle.DashLine))
			p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), self.radius, self.radius)
		badge(p, self.rect(), self.tier(), QColor(120, 220, 120) if glass.native.ready() else QColor(240, 180, 60))
		p.setPen(QColor(255, 255, 255, 200))
		p.drawText(10, 40, self.name)

	def tier(self):
		kernel = {'rust': 'Rust kernel', 'c': 'C kernel'}.get(glass.native.backend(), 'numpy')
		return f'ours · CPU · {self.style.style} · {kernel}'

	def mousePressEvent(self, e):
		self.press = e.globalPosition().toPoint() - self.pos()
		self.raise_()
		self.window().select(self)
		if self.window().gl is not None:
			self.window().gl.update()

	def mouseMoveEvent(self, e):
		if self.press is not None:
			self.move(e.globalPosition().toPoint() - self.press)
			self.schedule(low=True)

	def mouseReleaseEvent(self, e):
		self.press = None
		self.rebuild()


class NativeCard(QWidget):
	"""A transparent proxy for a native view: Qt takes the mouse, the NSView underneath is moved to match."""

	def __init__(self, parent, rect, kind, name, radius=40, style=0, tint=None, opacity=1.0, material='hudWindow', blending='withinWindow', state='active'):
		super().__init__(parent)
		if isinstance(style, str):  # a look gives a blur's material in the style slot
			material, style = style, 0
		self.kind, self.name, self.radius, self.style, self.tint = kind, name, radius, style, tint
		self.opacity, self.material, self.blending, self.state = opacity, material, blending, state
		self.setGeometry(rect)
		self.view = None
		self.parentView = None
		self.tintLayer = None
		self.press = None
		self.selected = False
		self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)

	def settings(self):
		return {'kind': self.kind, 'radius': self.radius, 'style': self.style, 'tint': self.tint, 'opacity': self.opacity,
		        'material': self.material, 'blending': self.blending, 'state': self.state}

	def attach(self, parentView):
		import objc
		import AppKit
		from Foundation import NSMakeRect
		g = self.geometry()
		self.parentView = parentView
		self.tintLayer = None
		self.view = newNativeView(AppKit, objc, self.kind, NSMakeRect(g.x(), g.y(), g.width(), g.height()))
		parentView.addSubview_(self.view)
		self.apply()

	def setKind(self, kind):
		"""Glass and blur are different classes: swap the view."""
		if kind == self.kind:
			return
		self.kind = kind
		if self.view is not None:
			self.view.removeFromSuperview()
			self.view = None
			self.attach(self.parentView)
		self.update()

	def apply(self):
		if self.view is None:
			return
		import AppKit
		self.tintLayer = applyNative(self.view, self.settings(), AppKit, self.tintLayer)
		self.sync()

	def sync(self):
		if self.view is not None:
			from Foundation import NSMakeRect
			g = self.geometry()
			self.view.setFrame_(NSMakeRect(g.x(), g.y(), g.width(), g.height()))
		self.update()

	def raise_(self):
		super().raise_()
		if self.view is not None:  # keep the native view above the Qt content, in the same order
			self.parentView.addSubview_positioned_relativeTo_(self.view, 1, None)

	def paintEvent(self, e):
		p = QPainter(self)
		if self.selected:
			p.setPen(QPen(QColor(255, 220, 80), 1, Qt.PenStyle.DashLine))
			p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), self.radius, self.radius)
		if self.kind == 'glass':
			badge(p, self.rect(), 'native · NSGlassEffectView', QColor(90, 170, 255))
		else:
			badge(p, self.rect(), 'native · NSVisualEffectView (blur)', QColor(190, 130, 255))
		p.setPen(QColor(255, 255, 255, 220))
		p.drawText(10, 40, self.name)

	def mousePressEvent(self, e):
		self.press = e.globalPosition().toPoint() - self.pos()
		self.raise_()
		self.window().select(self)
		if self.window().gl is not None:
			self.window().gl.update()

	def mouseMoveEvent(self, e):
		if self.press is not None:
			self.move(e.globalPosition().toPoint() - self.press)
			self.sync()

	def remove(self):
		if self.view is not None:
			self.view.removeFromSuperview()

	def mouseReleaseEvent(self, e):
		self.press = None


class Metrics(QWidget):
	"""Live numbers and a small graph: frames per second and the GPU layer's paint time, and the CPU cards' face
	times. Polls four times a second; with no frames for half a second it says idle."""

	def __init__(self, playground):
		super().__init__()
		self.playground = playground
		self.setMinimumHeight(150)
		self.faces = []  # (time, ms) of CPU faces
		self.timer = QTimer(self, interval=250, timeout=self.update)
		self.timer.start()

	def face(self, ms):
		self.faces.append((time.perf_counter(), ms))
		self.faces = self.faces[-240:]

	def paintEvent(self, e):
		p = QPainter(self)
		p.setRenderHint(QPainter.RenderHint.Antialiasing)
		r = self.rect().adjusted(0, 34, -1, -1)
		p.fillRect(r, QColor(24, 24, 28))
		now = time.perf_counter()
		gl = self.playground.gl
		engine = self.playground.engine
		frames = list(gl.frames) if gl is not None else []
		faces = [f for f in self.faces if now - f[0] < 5.0]
		if engine == 'gpu':
			recent = [f for f in frames if now - f[0] < 2.0]
			if len(recent) > 1 and now - recent[-1][0] < 0.5:
				span = recent[-1][0] - recent[0][0]
				fps = (len(recent) - 1) / span if span > 0 else 0
				paint = sum(f[1] for f in recent) / len(recent)
				line1 = f'GPU layer: {fps:.0f} fps, paint {paint:.1f} ms, {recent[-1][2]} GPU cards'
			else:
				line1 = 'GPU layer: idle (drag a card, or tick continuous)' if gl is not None and gl.ok else 'GPU layer: not running'
			line2 = 'no CPU faces: every card is a shader pass'
		elif engine == 'native':
			line1 = 'native views: composited by the system, no timings here'
			line2 = ''
		else:
			line1 = f'Engine {ENGINE_LABELS[engine]}: one face per card, rebuilt after a move'
			line2 = f'CPU faces: last {faces[-1][1]:.0f} ms, mean {sum(f[1] for f in faces) / len(faces):.0f} ms' if faces else 'CPU faces: none in the last 5 s'
		p.setPen(self.palette().text().color())
		p.drawText(0, 12, line1)
		p.drawText(0, 28, line2)
		if engine == 'native':
			return
		# graph: last 120 frame intervals (pink, ms) and paint times (green, ms), CPU faces (amber dots); 0..50 ms
		top = 50.0 if engine == 'gpu' else 300.0
		def ypos(ms):
			return r.bottom() - min(ms, top) / top * r.height()
		p.setPen(QPen(QColor(70, 70, 80), 1, Qt.PenStyle.DotLine))
		for ms in ((16.7, 33.3) if engine == 'gpu' else (100.0, 200.0)):
			p.drawLine(r.left(), int(ypos(ms)), r.right(), int(ypos(ms)))
			p.drawText(r.right() - 30, int(ypos(ms)) - 2, f'{ms:.0f}ms')
		tail = frames[-121:]
		n = max(1, len(tail) - 1)
		def xpos(i):
			return r.left() + i / 120 * r.width()
		p.setPen(QPen(QColor(255, 120, 200), 1.5))
		for i in range(1, len(tail)):
			a = (tail[i - 1][0] - tail[i - 2][0]) * 1000 if i > 1 else None
			b = (tail[i][0] - tail[i - 1][0]) * 1000
			if a is not None:
				p.drawLine(int(xpos(i - 1)), int(ypos(a)), int(xpos(i)), int(ypos(b)))
		p.setPen(QPen(QColor(120, 220, 120), 1.5))
		for i in range(1, len(tail)):
			p.drawLine(int(xpos(i - 1)), int(ypos(tail[i - 1][1])), int(xpos(i)), int(ypos(tail[i][1])))
		p.setPen(Qt.PenStyle.NoPen)
		p.setBrush(QColor(240, 180, 60))
		for t, ms in faces:
			p.drawEllipse(QPoint(int(r.right() - (now - t) / 5.0 * r.width()), int(ypos(ms))), 2, 2)
		p.setPen(QColor(160, 160, 170))
		p.drawText(r.left() + 4, r.top() + 12, 'pink frame gap · green GPU paint (ms)' if engine == 'gpu' else 'amber dots: CPU face build time (ms)')


class GpuCard(QWidget):
	"""A transparent proxy over the GPU layer: Qt takes the mouse, the GL widget draws the glass from `style` each frame."""

	def __init__(self, parent, gl, rect, style, name, squircle=True, radius=40):
		super().__init__(parent)
		self.gl, self.style, self.name, self.squircle, self.radius = gl, style, name, squircle, radius
		self.setGeometry(rect)
		self.press = None
		self.selected = False

	def schedule(self, low=False):
		self.gl.update()

	rebuild = schedule

	def paintEvent(self, e):
		p = QPainter(self)
		if self.selected:
			p.setPen(QPen(QColor(255, 220, 80), 1, Qt.PenStyle.DashLine))
			p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), self.radius, self.radius)
		badge(p, self.rect(), f'ours · GPU shader · {self.style.style}' if self.gl.ok else f'GPU failed: {self.gl.error[:40]}', QColor(255, 120, 200))
		p.setPen(QColor(255, 255, 255, 200))
		p.drawText(10, 40, self.name)

	def mousePressEvent(self, e):
		self.press = e.globalPosition().toPoint() - self.pos()
		self.raise_()
		self.window().select(self)
		if self.window().gl is not None:
			self.window().gl.update()

	def mouseMoveEvent(self, e):
		if self.press is not None:
			self.move(e.globalPosition().toPoint() - self.press)
			self.gl.update()

	def mouseReleaseEvent(self, e):
		self.press = None


class Playground(QWidget):
	W, H = 1180, 820

	def __init__(self, scale=2, engine='numpy', avail=None, state=None):
		super().__init__()
		self.engine = engine
		self.avail = avail or availability()
		self.setWindowTitle(f'Glass playground · {ENGINE_LABELS[engine]}')
		self.ground = Ground(self.W, self.H, scale)
		self.stage = QWidget(self)
		self.stage.setFixedSize(self.W, self.H)
		self.gpu = []
		self.gl = None
		if engine == 'gpu':
			import glass_gpu
			self.gl = glass_gpu.GpuGround(self.ground.image, self._stacked, scale)
			self.gl.setParent(self.stage)
			self.gl.setGeometry(0, 0, self.W, self.H)
		else:
			self.ground.setParent(self.stage)
		self.cards = []
		self.native = []
		self._parentView = None
		self.current = None
		self.wantSelected = -1
		self.warning = kernelMismatch(engine)
		if state:
			self.restore(state)
		if not (self.cards or self.gpu or self.native):
			self.defaultLayout()
		self.panel = QWidget()
		self.form = QFormLayout(self.panel)
		self.engineLabel = QLabel(f'Engine: {ENGINE_LABELS[engine]}')
		self.engineLabel.setStyleSheet('font-weight: bold; font-size: 15px')
		self.form.addRow(self.engineLabel)
		self.warnLabel = QLabel(self.warning)
		self.warnLabel.setWordWrap(True)
		self.warnLabel.setStyleSheet('color: #e0a030; font-weight: bold')
		self.warnLabel.setVisible(bool(self.warning))
		self.form.addRow(self.warnLabel)
		self.openIn = QComboBox()
		self.openIn.setToolTip('opens a new window on another engine, with these cards')
		model = self.openIn.model()
		self.openIn.addItem('Open in…')
		for e in ENGINES:
			ok, why = self.avail[e]
			here = e == engine
			self.openIn.addItem(ENGINE_LABELS[e] + ('  (this window)' if here else ''), e)
			item = model.item(self.openIn.count() - 1)
			self.openIn.setItemData(self.openIn.count() - 1, 'this window' if here else (why or 'opens a new window'), Qt.ItemDataRole.ToolTipRole)
			if not ok:
				item.setEnabled(False)
		model.item(0).setEnabled(False)
		self.openButton = QPushButton('Open')
		self.openButton.clicked.connect(self.openSelected)
		row = QHBoxLayout()
		row.addWidget(self.openIn, 1)
		row.addWidget(self.openButton)
		self.form.addRow(row)
		self.title = QLabel('Select a card')
		self.form.addRow(self.title)
		self.sliders = {}
		for name, lo, hi, step, tip in PARAMS:
			s = QSlider(Qt.Orientation.Horizontal)
			s.setRange(0, int(round((hi - lo) / step)))
			s.setToolTip(tip)
			s.valueChanged.connect(lambda v, n=name, lo=lo, st=step: self.changed(n, lo + v * st))
			label = QLabel(name)
			label.setToolTip(tip)
			self.form.addRow(label, s)
			self.sliders[name] = (s, lo, step)
		self.edgeBox = QWidget()
		self.edgeForm = QFormLayout(self.edgeBox)
		self.edgeForm.setContentsMargins(0, 0, 0, 0)
		self.edge = QComboBox()
		self.edge.addItems([*EDGE_NAMES, *EDGE_EXTRA])
		self.edge.currentIndexChanged.connect(self.setEdge)
		self.edgeForm.addRow('edge', self.edge)
		self.exponent = QSlider(Qt.Orientation.Horizontal)
		self.exponent.setRange(10, 80)   # 1.0 .. 8.0
		self.exponent.setValue(40)
		self.exponent.valueChanged.connect(self.setEdge)
		self.edgeForm.addRow('exponent', self.exponent)
		self.edgeWidth = QSlider(Qt.Orientation.Horizontal)
		self.edgeWidth.setRange(1, 100)   # share of the bevel the shape occupies from the rim, 0.01 .. 1
		self.edgeWidth.setValue(100)
		self.edgeWidth.setToolTip('the share of the bevel the shape covers from the rim; the rest is flat')
		self.edgeWidth.valueChanged.connect(self.setEdge)
		self.edgeForm.addRow('edge width', self.edgeWidth)
		self.edgeHeight = QSlider(Qt.Orientation.Horizontal)
		self.edgeHeight.setRange(1, 400)   # in bevel widths, 0.01 .. 4
		self.edgeHeight.setValue(100)
		self.edgeHeight.setToolTip('how tall the shape rises, in bevel widths (1 as it is drawn)')
		self.edgeHeight.valueChanged.connect(self.setEdge)
		self.edgeForm.addRow('edge height', self.edgeHeight)
		self.chamferAngle = QSlider(Qt.Orientation.Horizontal)
		self.chamferAngle.setRange(5, 85)
		self.chamferAngle.setValue(int(round(glass.CHAMFER_ANGLE)))
		self.chamferAngle.setToolTip('the ramp\'s slope in degrees (a chamfer\'s height is width * tan(angle))')
		self.chamferAngle.valueChanged.connect(self.setEdge)
		self.edgeForm.addRow('chamfer angle', self.chamferAngle)
		self.edgeEditor = CurveEditor(glass)
		self.edgeEditor.changed.connect(self.editedEdge)
		self.edgeForm.addRow(self.edgeEditor)
		self.copyEdgeButton = QPushButton('Copy edge')
		self.copyEdgeButton.setToolTip('puts the edge as YAML on the clipboard')
		self.copyEdgeButton.clicked.connect(self.copyEdge)
		self.edgeForm.addRow(self.copyEdgeButton)
		self.edgeNote = QLabel('')
		self.edgeNote.setStyleSheet('color: #c9a227')
		self.edgeForm.addRow(self.edgeNote)
		self.form.addRow(self.edgeBox)
		self._edgeRows()
		self.squircle = QCheckBox('squircle corners')
		self.squircle.toggled.connect(self.setSquircle)
		self.form.addRow(self.squircle)
		self.radius = QSlider(Qt.Orientation.Horizontal)
		self.radius.setRange(0, 150)
		self.radius.valueChanged.connect(self.setRadius)
		self.form.addRow('corner radius', self.radius)
		if engine == 'gpu':
			self.mergeBox = QCheckBox('merge nearby panes')
			self.mergeBox.setToolTip('liquid panes of the same style join into one smooth-min pass when their axis gaps are under the merge distance (default off)')
			self.mergeBox.toggled.connect(self.setMerge)
			self.form.addRow(self.mergeBox)
			self.mergeSlider = QSlider(Qt.Orientation.Horizontal)
			self.mergeSlider.setRange(0, 160)
			self.mergeSlider.setValue(80)
			self.mergeSlider.setToolTip('distance under which liquid panes link and the neck is smoothed, logical px')
			self.mergeSlider.valueChanged.connect(self.setMergeDistance)
			self.form.addRow('merge distance', self.mergeSlider)
		self._buildNativeControls()
		self.kinds = QComboBox()
		self.kinds.addItems(list(NATIVE_LOOKS if engine == 'native' else LOOKS))
		self.form.addRow('add look', self.kinds)
		buttons = QHBoxLayout()
		for text, fn in (('Add', self.addCard), ('Copy selected', self.copyCard), ('Remove', self.removeCard)):
			b = QPushButton(text)
			b.clicked.connect(fn)
			buttons.addWidget(b)
		self.form.addRow(buttons)
		self.continuous = QCheckBox('continuous redraw (max fps)')
		self.continuous.toggled.connect(self.setContinuous)
		self.form.addRow(self.continuous)
		self.metrics = Metrics(self)
		self.form.addRow(self.metrics)
		self.nativeNote = QLabel('')
		self.nativeNote.setStyleSheet('color: #c9a227')
		self.nativeNote.setWordWrap(True)
		self.form.addRow(self.nativeNote)
		self.statusLabel = QLabel('')
		self.statusLabel.setWordWrap(True)
		self.form.addRow(self.statusLabel)
		self.panel.setFixedWidth(340)
		row = QHBoxLayout(self)
		row.setContentsMargins(0, 0, 0, 0)
		row.addWidget(self.stage)
		row.addWidget(self.panel)

	def _buildNativeControls(self):
		"""Controls for the selected native card; all stay disabled unless one is selected (a native window)."""
		appkit = None
		if sys.platform == 'darwin':
			try:
				import AppKit as appkit
			except ImportError:
				pass
		self.nkind = QComboBox()
		self.nkind.addItem('glass (NSGlassEffectView, macOS 26)', 'glass')
		self.nkind.addItem('blur (NSVisualEffectView)', 'vev')
		self.nstyle = QComboBox()
		self.nstyle.addItems(list(NATIVE_GLASS_STYLES))
		self.nmaterial = QComboBox()
		for name, _ in nativeMaterials(appkit):
			self.nmaterial.addItem(name, name)
		self.nblending = QComboBox()
		self.nblending.addItems(list(NATIVE_BLENDING))
		self.nstate = QComboBox()
		self.nstate.addItems(list(NATIVE_STATE))
		self.ntint = QPushButton('tint…')
		self.ntintNone = QPushButton('none')
		tintRow = QHBoxLayout()
		tintRow.addWidget(self.ntint)
		tintRow.addWidget(self.ntintNone)
		self.nopacity = QSlider(Qt.Orientation.Horizontal)
		self.nopacity.setRange(0, 100)
		self.nopacity.setValue(100)
		self.nkind.currentIndexChanged.connect(self.setNativeKind)
		self.nstyle.currentIndexChanged.connect(self.setNativeStyle)
		self.nmaterial.currentIndexChanged.connect(lambda _: self.setNativeField('material', self.nmaterial.currentData()))
		self.nblending.currentIndexChanged.connect(lambda _: self.setNativeField('blending', self.nblending.currentText()))
		self.nstate.currentIndexChanged.connect(lambda _: self.setNativeField('state', self.nstate.currentText()))
		self.ntint.clicked.connect(self.pickNativeTint)
		self.ntintNone.clicked.connect(lambda: self.setNativeField('tint', None))
		self.nopacity.valueChanged.connect(lambda v: self.setNativeField('opacity', v / 100))
		for label, w in (('native kind', self.nkind), ('glass style', self.nstyle), ('blur material', self.nmaterial),
		                 ('blending', self.nblending), ('state', self.nstate), ('native tint', tintRow), ('native opacity', self.nopacity)):
			self.form.addRow(label, w)
		self.nativeWidgets = [self.nkind, self.nstyle, self.nmaterial, self.nblending, self.nstate, self.ntint, self.ntintNone, self.nopacity]
		note = QLabel('Apple exposes presets only: no blur or frost amount.')
		note.setWordWrap(True)
		note.setStyleSheet('color: #888')
		self.form.addRow(note)
		self.setNativeControls(None)

	def setNativeControls(self, card):
		"""Enable the native controls for a selected NativeCard and show its values; disable them for anything else."""
		on = isinstance(card, NativeCard)
		for w in self.nativeWidgets:
			w.blockSignals(True)
		if on:
			self.nkind.setCurrentIndex(self.nkind.findData(card.kind))
			self.nstyle.setCurrentIndex(card.style if card.style in (0, 1) else 0)
			self.nmaterial.setCurrentIndex(max(0, self.nmaterial.findData(card.material)))
			self.nblending.setCurrentText(card.blending)
			self.nstate.setCurrentText(card.state)
			self.nopacity.setValue(int(round(card.opacity * 100)))
		for w in self.nativeWidgets:
			w.blockSignals(False)
		glassKind = on and card.kind == 'glass'
		self.nkind.setEnabled(on)
		self.nstyle.setEnabled(glassKind)
		for w in (self.nmaterial, self.nblending, self.nstate):
			w.setEnabled(on and not glassKind and w.count() > 0)
		for w in (self.ntint, self.ntintNone, self.nopacity):
			w.setEnabled(on)

	def setNativeField(self, name, value):
		c = self.current
		if isinstance(c, NativeCard):
			setattr(c, name, value)
			c.apply()

	def setNativeKind(self, i):
		if isinstance(self.current, NativeCard):
			self.current.setKind(self.nkind.itemData(i))
			self.setNativeControls(self.current)

	def pickNativeTint(self):
		c = self.current
		if not isinstance(c, NativeCard):
			return
		from PySide6.QtWidgets import QColorDialog
		start = QColor.fromRgbF(*c.tint) if c.tint else QColor(30, 150, 170, 90)
		got = QColorDialog.getColor(start, self, 'native tint', QColorDialog.ColorDialogOption.ShowAlphaChannel)
		if got.isValid():
			self.setNativeField('tint', (got.redF(), got.greenF(), got.blueF(), got.alphaF()))

	def defaultLayout(self):
		if self.engine == 'native':
			for i, (name, (kind, radius, style, tint)) in enumerate(NATIVE_LOOKS.items()):
				rect = QRect(30 + (i % 4) * 280, 30 + (i // 4) * 230, 260, 200)
				self.native.append(NativeCard(self.stage, rect, kind, 'native: ' + name, radius, style, tint))
			return
		rects = [QRect(30, 30, 260, 200), QRect(310, 30, 300, 200), QRect(630, 30, 260, 200), QRect(910, 30, 240, 200),
		         QRect(30, 250, 260, 200), QRect(310, 250, 300, 200)]
		for rect, (name, (spec, sq, radius)) in zip(rects, LOOKS.items()):
			self.newCard(rect, glass.decode(spec), 'ours: ' + name, sq, radius)

	def snapshot(self):
		"""The cards, bottom first, as JSON-able data: what "Open in..." hands to the next window."""
		cards = []
		for c in self.stage.children():
			if isinstance(c, (OurCard, GpuCard)):
				cards.append({'kind': 'ours', 'name': c.name, 'rect': [c.x(), c.y(), c.width(), c.height()], 'squircle': c.squircle,
				              'radius': c.radius, 'style': styleToJson(c.style)})
			elif isinstance(c, NativeCard):
				cards.append({'kind': 'native', 'name': c.name, 'rect': [c.x(), c.y(), c.width(), c.height()], **nativeToJson(c)})
		order = [c for c in self.stage.children() if isinstance(c, (OurCard, GpuCard, NativeCard))]
		return {'version': STATE_VERSION, 'cards': cards, 'selected': order.index(self.current) if self.current in order else -1}

	def restore(self, state):
		"""Recreate the cards of another window. Native cards only live in a native window, and ours become a regular native glass there."""
		for d in state.get('cards', []):
			rect = QRect(*d['rect'])
			if d['kind'] == 'ours':
				if self.engine == 'native':
					self.native.append(NativeCard(self.stage, rect, 'glass', d['name'], d['radius']))
				else:
					self.newCard(rect, styleFromJson(d['style']), d['name'], d['squircle'], d['radius'])
			elif self.engine == 'native':
				self.native.append(NativeCard(self.stage, rect, name=d['name'], **nativeFromJson(d)))
		self.wantSelected = state.get('selected', -1)

	def _stacked(self):
		"""Our and GPU cards, bottom first, as the stage stacks them."""
		return [w for w in self.stage.children() if isinstance(w, (OurCard, GpuCard)) and w.isVisible()]

	def _place(self):
		"""Where a new card goes: a free-ish spot that steps along as cards are added."""
		n = len(self.cards) + len(self.native)
		return QRect(60 + (n * 37) % 700, 80 + (n * 53) % 420, 260, 200)

	def newCard(self, rect, style, name, squircle, radius):
		"""One of our cards, on this window's engine: a shader pass (gpu) or a CPU face (rust, c, numpy)."""
		if self.engine == 'gpu':
			card = GpuCard(self.stage, self.gl, rect, style, name, squircle, radius)
			self.gpu.append(card)
		else:
			card = OurCard(self.stage, self.ground, rect, style, name, squircle, radius)
			self.cards.append(card)
		return card

	def addCard(self):
		look = self.kinds.currentText()
		rect = self._place()
		if self.engine == 'native':
			if self._parentView is None:
				self.status('native cards need macOS and PyObjC')
				return
			kind, radius, style, tint = NATIVE_LOOKS[look]
			card = NativeCard(self.stage, rect, kind, 'native: ' + look, radius, style, tint)
			card.show()
			card.attach(self._parentView)
			self.native.append(card)
			card.raise_()
		else:
			spec, sq, radius = LOOKS[look]
			card = self.newCard(rect, glass.decode(spec), 'ours: ' + look, sq, radius)
			card.show()
			card.rebuild()
		self.select(card)

	def copyCard(self):
		c = self.current
		if isinstance(c, (OurCard, GpuCard)):
			card = self.newCard(c.geometry().translated(30, 30), c.style, c.name + ' copy', c.squircle, c.radius)
			card.show()
			card.rebuild()
			self.select(card)
		elif isinstance(c, NativeCard):
			native = NativeCard(self.stage, c.geometry().translated(30, 30), name=c.name + ' copy', **nativeFromJson(nativeToJson(c)))
			native.show()
			native.attach(self._parentView)
			self.native.append(native)
			native.raise_()
			self.select(native)

	def removeCard(self):
		c = self.current
		if c is None:
			return
		if isinstance(c, OurCard):
			self.cards.remove(c)
		elif isinstance(c, GpuCard):
			self.gpu.remove(c)
			self.gl.update()
		else:
			c.remove()
			self.native.remove(c)
		c.hide()
		c.deleteLater()
		self.current = None
		self.title.setText('Select a card')

	def setContinuous(self, on):
		if self.gl is not None:
			self.gl.continuous = on
			self.gl.update()

	def setMerge(self, on):
		if self.gl is not None:
			self.gl.merge = bool(on)
			self.gl.update()

	def setMergeDistance(self, v):
		if self.gl is not None:
			self.gl.mergeDistance = float(v)
			self.gl.update()

	def openSelected(self):
		engine = self.openIn.currentData()
		if not engine or engine == self.engine:
			self.status('pick another engine in the list')
			return
		self.openEngine(engine)

	def openEngine(self, engine, shot=None):
		"""Start a new window of `engine` with these cards: a child process with the environment that makes it pick that kernel."""
		handle, path = tempfile.mkstemp(prefix='glass-playground-', suffix='.json')
		with os.fdopen(handle, 'w') as f:
			json.dump(self.snapshot(), f)
		argv, env = launchCommand(engine, state=path, shot=shot, scale=self.ground.scale)
		subprocess.Popen(argv, env=env)
		self.status(f'opened a window on {ENGINE_LABELS[engine]}')
		return argv, env

	def status(self, text):
		self.statusLabel.setText(text)

	def showEvent(self, e):
		super().showEvent(e)
		if sys.platform == 'darwin' and self.native and not any(n.view for n in self.native):
			import objc
			import ctypes
			parentView = objc.objc_object(c_void_p=ctypes.c_void_p(int(self.stage.winId())))
			self._parentView = parentView
			for n in self.native:
				n.attach(parentView)
		for c in self.cards:
			c.rebuild()
		everything = self.gpu + self.cards + self.native
		order = [c for c in self.stage.children() if c in everything]
		want = self.wantSelected
		self.select(order[want] if 0 <= want < len(order) else everything[0])

	def select(self, card):
		for c in self.cards + self.native + self.gpu:
			c.selected = c is card
			c.update()
		self.current = card
		self.title.setText(card.name)
		if isinstance(card, (OurCard, GpuCard)):
			for name, (s, lo, step) in self.sliders.items():
				s.blockSignals(True)
				s.setValue(int(round((getattr(card.style, name) - lo) / step)) if hasattr(card.style, name) else 0)
				s.blockSignals(False)
			self.showEdge(getattr(card.style, 'edge', 'squircle'))
			liquid = card.style.style == 'liquid'
			self.setSlidersFor(liquid)
			self.setEdgeEnabled(liquid, '' if liquid else 'frost: no bevel, the edge does not apply')
			self.squircle.blockSignals(True)
			self.squircle.setChecked(card.squircle)
			self.squircle.blockSignals(False)
			self.radius.blockSignals(True)
			self.radius.setValue(int(card.radius))
			self.radius.blockSignals(False)
		else:
			self.radius.blockSignals(True)
			self.radius.setValue(int(card.radius))
			self.radius.blockSignals(False)
			self.setEdgeEnabled(False, 'native glass: edge not adjustable')
			self.setSlidersFor(None)
		self.setNativeControls(card)

	FROST_USES = ('blur', 'tintAmount', 'shine', 'blurRim', 'blurFalloff', 'vibrancy')

	def setSlidersFor(self, liquid):
		"""Which of our sliders mean something for the selected card: all for liquid, blur/tint/shine for frost, none for native."""
		for name, (s, lo, step) in self.sliders.items():
			s.setEnabled(liquid is True or (liquid is False and name in self.FROST_USES))
		self.squircle.setEnabled(liquid is not None)
		self.radius.setEnabled(True)
		self.nativeNote.setText('native glass: our sliders and the edge do not apply; use the native controls and the corner radius' if liquid is None else
		                        ('frost: no bevel, so only blur, tint amount and shine apply' if liquid is False else ''))

	def changed(self, name, value):
		c = self.current
		if isinstance(c, (OurCard, GpuCard)) and (c.style.style == 'liquid' or name in self.FROST_USES):
			c.style = replace(c.style, **{name: value})
			c.schedule(low=False)

	def _edgeRows(self):
		kind = self.edge.currentText()
		self.edgeForm.setRowVisible(self.exponent, kind == 'exponent')
		self.edgeForm.setRowVisible(self.edgeWidth, True)
		self.edgeForm.setRowVisible(self.edgeHeight, kind != 'chamfer')
		self.edgeForm.setRowVisible(self.chamferAngle, kind == 'chamfer')

	def setEdgeEnabled(self, on, note=''):
		for w in (self.edge, self.exponent, self.edgeWidth, self.edgeHeight, self.chamferAngle, self.edgeEditor, self.copyEdgeButton):
			w.setEnabled(on)
		self.edgeNote.setText(note)

	def showEdge(self, edge):
		"""Load a card's decoded edge into the controls and the curve editor, without changing the card."""
		widgets = (self.edge, self.exponent, self.edgeWidth, self.edgeHeight, self.chamferAngle)
		for w in widgets:
			w.blockSignals(True)
		width = height = 1.0
		base = edge
		if isinstance(edge, tuple) and edge[0] == 'shaped':
			_, base, width, height = edge
		if base == 'chamfer' or (isinstance(base, tuple) and base[0] == 'chamfer'):
			width, angle = (glass.CHAMFER_WIDTH, glass.CHAMFER_ANGLE) if base == 'chamfer' else base[1:]
			self.edge.setCurrentIndex(EDGE_NAMES.index('chamfer'))
			self.chamferAngle.setValue(int(round(angle)))
		elif isinstance(base, str):
			self.edge.setCurrentIndex(EDGE_NAMES.index(base))
		elif isinstance(base, float):
			self.edge.setCurrentIndex(len(EDGE_NAMES))
			self.exponent.setValue(int(round(base * 10)))
		else:
			self.edge.setCurrentIndex(len(EDGE_NAMES) + 1)
		self.edgeWidth.setValue(int(round(width * 100)))
		self.edgeHeight.setValue(min(400, max(1, int(round(height * 100)))))
		for w in widgets:
			w.blockSignals(False)
		self.edgeEditor.setEdge(edge)
		self._edgeRows()

	def _edgeFromControls(self):
		kind = self.edge.currentText()
		width, height = self.edgeWidth.value() / 100, self.edgeHeight.value() / 100
		if kind == 'chamfer':
			return glass.decodeEdge({'shape': 'chamfer', 'width': width, 'angle': self.chamferAngle.value()})
		if kind == 'exponent':
			return glass.decodeEdge({'shape': self.exponent.value() / 10, 'width': width, 'height': height})
		if kind == 'custom':
			self.edgeEditor.setWidthHeight(width, height)
			return self.edgeEditor.edge()
		return glass.decodeEdge({'shape': kind, 'width': width, 'height': height})

	def setEdge(self, *_):
		c = self.current
		self._edgeRows()
		if isinstance(c, (OurCard, GpuCard)) and c.style.style == 'liquid':
			if self.edge.currentText() == 'custom' and self.sender() is self.edge:
				self.edgeEditor.setPoints(self.edgeEditor.points())   # start from the shape that was showing
			edge = self._edgeFromControls()
			if self.edge.currentText() != 'custom':
				self.edgeEditor.setEdge(edge)
			c.style = replace(c.style, edge=edge)
			c.schedule(low=False)

	def editedEdge(self, edge, final):
		"""The curve editor changed the edge: the card takes it live (a CPU face half size while the point moves)."""
		c = self.current
		if self.edge.currentText() != 'custom':
			self.edge.blockSignals(True)
			self.edge.setCurrentIndex(len(EDGE_NAMES) + 1)
			self.edge.blockSignals(False)
			self._edgeRows()
		if isinstance(c, (OurCard, GpuCard)) and c.style.style == 'liquid':
			c.style = replace(c.style, edge=edge)
			c.schedule(low=not final)

	def copyEdge(self):
		c = self.current
		if not isinstance(c, (OurCard, GpuCard)):
			return
		edge = c.style.edge
		if isinstance(edge, str):
			text = f'edge: {edge}'
		elif isinstance(edge, float):
			text = f'edge: {edge:g}'
		elif edge[0] == 'chamfer':
			text = f'edge: {{shape: chamfer, width: {edge[1]:g}, angle: {edge[2]:g}}}'
		elif edge[0] == 'shaped':
			_, base, width, height = edge
			if isinstance(base, tuple):
				shape = 'shape: custom, points: [' + ', '.join(f'[{x:.4f}, {h:.4f}]' for x, h in base[1:-1]) + ']'
			else:
				shape = f'shape: {base:g}' if isinstance(base, float) else f'shape: {base}'
			text = f'edge: {{{shape}, width: {width:g}, height: {height:g}}}'
		else:
			text = 'edge: [' + ', '.join(f'[{x:.4f}, {h:.4f}]' for x, h in edge[1:-1]) + ']'
		QApplication.clipboard().setText(text)
		self.status(f'copied  {text}')

	def setSquircle(self, on):
		if isinstance(self.current, (OurCard, GpuCard)):
			self.current.squircle = on
			self.current.schedule(low=False)

	def setRadius(self, v):
		c = self.current
		if isinstance(c, (OurCard, GpuCard)):
			c.radius = v
			c.schedule(low=False)
		elif isinstance(c, NativeCard):
			c.radius = v
			c.apply()

	def setNativeStyle(self, i):
		if isinstance(self.current, NativeCard):
			self.current.style = i
			self.current.apply()


def main(argv=None):
	p = argparse.ArgumentParser()
	p.add_argument('--engine', choices=ENGINES, help='gpu, rust, c, numpy or native (default: the best there is; native only on request)')
	p.add_argument('--state', help='a JSON file of cards from another window ("Open in...")')
	p.add_argument('--shot')
	p.add_argument('--scale', type=int, default=0, help='ground pixel ratio (default: the screen\'s)')
	p.add_argument('--merge', action='store_true', help='gpu engine: merge nearby liquid panes into one smooth-min pass (default off)')
	p.add_argument('--merge-distance', type=float, default=80.0, help='gpu engine: merge distance in logical px (default 80)')
	o = p.parse_args(argv)
	import glass_gpu
	glass_gpu.useCoreProfile()
	app = QApplication([])
	avail = availability(glProbe())
	engine = o.engine or bestEngine(avail)
	if not avail[engine][0]:
		print(f'engine {engine} cannot run here: {avail[engine][1]}', file=sys.stderr)
		if o.engine in ('native', 'gpu'):
			sys.exit(2)   # asked for by name: say no rather than show a different engine
	scale = o.scale or max(1, round(app.primaryScreen().devicePixelRatio()))
	state = None
	if o.state:
		try:
			state = json.loads(Path(o.state).read_text())
		except (OSError, ValueError) as error:
			print(f'could not read --state {o.state}: {error}', file=sys.stderr)
	w = Playground(scale, engine, avail, state)
	if getattr(w, 'mergeSlider', None) is not None:
		w.mergeSlider.setValue(int(round(o.merge_distance)))
		if o.merge:
			w.mergeBox.setChecked(True)
	w.show()
	if o.shot:
		def snap():
			w.grab().save(o.shot)
			print('wrote', o.shot, '·', w.windowTitle(), '· kernel', glass.native.backend())
			app.quit()
		QTimer.singleShot(2500, snap)
	app.exec()


if __name__ == '__main__':
	main()
