#!/usr/bin/env python
"""Render Stone.qml and Ice.qml offscreen-ish for tests/ui/test_stone_render.py (run in its own process with a window server).

Writes <out>/stone-<F>.png, <out>/ice-12.png, <out>/metrics.json.
"""
import argparse
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

QL = Path(__file__).resolve().parents[2] / 'src' / 'LevityDash' / 'devtools' / 'lava_quick'
TERMS = ['62°', -10.0, 98.0]   # text, low, high


def _no_activate():
	"""Stay out of the Dock/frontmost list: capture windows must never take the keyboard from whoever is typing."""
	try:
		import ctypes, ctypes.util
		objc = ctypes.CDLL(ctypes.util.find_library('objc'))
		objc.objc_getClass.restype = ctypes.c_void_p
		objc.objc_getClass.argtypes = [ctypes.c_char_p]
		objc.sel_registerName.restype = ctypes.c_void_p
		objc.sel_registerName.argtypes = [ctypes.c_char_p]
		msg0 = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(('objc_msgSend', objc))
		nsapp = msg0(objc.objc_getClass(b'NSApplication'), objc.sel_registerName(b'sharedApplication'))
		msg1 = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long)(('objc_msgSend', objc))
		msg1(nsapp, objc.sel_registerName(b'setActivationPolicy:'), 1)
	except Exception:
		pass


def main() -> int:
	ap = argparse.ArgumentParser()
	ap.add_argument('--out', required=True)
	ap.add_argument('--temps', default='98,84,76,62,50,40,32,28,22,12')
	args = ap.parse_args()
	out = Path(args.out)
	out.mkdir(parents=True, exist_ok=True)
	sys.path.insert(0, str(QL))
	from PySide6.QtCore import QUrl
	from PySide6.QtGui import QGuiApplication, QImage, QPainter, QColor
	from PySide6.QtQuick import QQuickView
	import bake
	from freeze import freeze, weather

	spec = importlib.util.spec_from_file_location('levity_thermal_state', QL.parents[1] / 'lib' / 'ui' / 'thermal_state.py')
	thermal = importlib.util.module_from_spec(spec)
	sys.modules[spec.name] = thermal
	spec.loader.exec_module(thermal)

	app = QGuiApplication(sys.argv[:1])
	_no_activate()
	qml = out / 'frame.qml'
	qml.write_text('''import QtQuick
import "file:%s"
Item {
	id: root
	property string baked: ""
	property string iceBaked: ""
	property var state: null
	property var props: ({ powder: 0.5, rim: 0.9, wet: 0, bevel: 0.068 })
	property real clock: 0
	readonly property real bw: Math.min(width, height * 0.93 * 2.5 / 1.7)
	readonly property real bh: bw * 1.7 / 2.5
	readonly property real bx: Math.round((width - bw) / 2)
	readonly property real by: Math.round((height - bh) / 2 + bh * 0.045)
	Item { id: scene; anchors.fill: parent
		Rectangle { anchors.fill: parent; color: "#203040" } }
	Stone { id: s; objectName: "s"; x: root.bx; y: root.by; width: root.bw; height: root.bh; groundItem: scene; baked: root.baked; targetState: root.state; fromState: root.state; clock: root.clock; powder: root.props.powder; rim: root.props.rim; wet: root.props.wet; bevel: root.props.bevel }
	Ice { id: i; objectName: "i"; x: root.bx; y: root.by; width: root.bw; height: root.bh; groundItem: scene; baked: root.iceBaked; powder: root.props.powder; rim: root.props.rim; wet: root.props.wet; bevel: root.props.bevel }
}
''' % str(QL))
	from PySide6.QtCore import Qt
	view = QQuickView()
	view.setFlags(Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.FramelessWindowHint)   # keep the keyboard
	view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
	view.setSource(QUrl.fromLocalFile(str(qml)))
	if view.status() != QQuickView.Status.Ready:
		raise SystemExit('\n'.join(e.toString() for e in view.errors()))
	root = view.rootObject()
	view.resize(440, 440)
	view.show()

	def wait(timeout=6.0):
		end = time.perf_counter() + timeout
		while time.perf_counter() < end:
			app.processEvents()
			time.sleep(0.01)
		for _ in range(3):
			app.processEvents()
			time.sleep(0.01)

	def grab(name):
		img = view.grabWindow()
		img.setDevicePixelRatio(1.0)
		path = out / name
		img.save(str(path), 'PNG')
		return img

	def stats(img):
		import numpy as np
		picture = img.convertToFormat(QImage.Format.Format_RGB888)
		a = np.frombuffer(picture.constBits(), np.uint8).reshape(picture.height(), picture.bytesPerLine())[:, :picture.width() * 3].reshape(picture.height(), picture.width(), 3)
		black = (a.max(2) <= 2).mean()
		nonbackground = (np.abs(a.astype(int) - np.array([0x20, 0x30, 0x40])).max(2) > 12).mean()
		alpha = img.pixelColor(10, 10).alpha()
		return {'black_share': float(black), 'ink_share': float(nonbackground), 'alpha': int(alpha), 'finite': bool(np.isfinite(a.astype(float)).all())}

	# all stone frames, with their own weather, on the same plain sky
	text_low, text_high = TERMS[0], TERMS[2]
	metrics = {'stone': {}, 'ice12': {}}
	for t in [float(v) for v in args.temps.split(',')]:
		c = (t - 32) / 1.8
		folder = out / f'stone-{int(t)}'
		if not (folder / 'stoneseams.png').is_file():
			folder.mkdir(parents=True, exist_ok=True)
			for name, pic in bake.stonepictures(text_low, c).items():
				pic.save(str(folder / f'{name}.png'))
		_, props = weather(c)
		root.setProperty('baked', QUrl.fromLocalFile(str(folder)).toString())
		root.setProperty('iceBaked', '')
		root.setProperty('state', list(thermal.stateAt(c).values()))
		root.setProperty('props', props)
		from PySide6.QtQuick import QQuickItem
		root.findChild(QQuickItem, 's').setProperty('visible', True)
		root.findChild(QQuickItem, 'i').setProperty('visible', False)
		wait(0.5)
		clk = 0.0
		for _ in range(40):
			clk += 0.033
			root.setProperty('clock', clk)
			app.processEvents()
			time.sleep(0.002)
		img = grab(f'stone-{int(t)}.png')
		metrics['stone'][str(int(t))] = stats(img)

	# ice at 12 for the hand-over comparison
	c12 = (12 - 32) / 1.8
	args12, props12 = weather(c12)
	ice = out / 'ice-12'
	if not (ice / 'shape.png').is_file():
		ice.mkdir(parents=True, exist_ok=True)
		for name, pic in freeze(text_low, **args12).items():
			pic.save(str(ice / f'{name}.png'))
	from PySide6.QtQuick import QQuickItem
	root.findChild(QQuickItem, 's').setProperty('visible', False)
	root.findChild(QQuickItem, 'i').setProperty('visible', True)
	root.setProperty('baked', '')
	root.setProperty('iceBaked', QUrl.fromLocalFile(str(ice)).toString())
	root.setProperty('props', props12)
	wait(0.8)
	ice_img = grab('ice-12.png')
	metrics['ice12'] = stats(ice_img)

	# compare with the stone 12 frame
	import numpy as np
	a = QImage(str(out / 'stone-12.png')).convertToFormat(QImage.Format.Format_RGB888)
	b = ice_img.convertToFormat(QImage.Format.Format_RGB888)
	aa = np.frombuffer(a.constBits(), np.uint8).reshape(a.height(), a.bytesPerLine())[:, :a.width() * 3].reshape(a.height(), a.width(), 3).astype(int)
	bb = np.frombuffer(b.constBits(), np.uint8).reshape(b.height(), b.bytesPerLine())[:, :b.width() * 3].reshape(b.height(), b.width(), 3).astype(int)
	d = np.abs(aa - bb)
	metrics['compare12'] = {'mean': float(d.mean()), 'max': int(d.max()), 'p99': float(np.percentile(d.max(2), 99))}
	(out / 'metrics.json').write_text(json.dumps(metrics, indent=1))
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
