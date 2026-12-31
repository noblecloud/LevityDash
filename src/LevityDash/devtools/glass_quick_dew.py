"""Clips and stills of morning dew and frost on the Qt Quick glass, driven by the real model (`lib/ui/dewfrost.py`).

  python src/LevityDash/devtools/glass_quick_dew.py --scenario dew --out dew.png --time 4:30
  python src/LevityDash/devtools/glass_quick_dew.py --scenario frost --frames DIR --fps 12     # and DIR/dewfrost-frost.mp4
  python src/LevityDash/devtools/glass_quick_dew.py --scenario black --frames DIR

Scenarios:
  dew    dew building overnight: 18:00 to 06:00, clear and calm, air 8 C, dew point 7 C
  frost  a hoar-frosted pane (built over the 10 h night before) burning off from 06:00 to 10:00 as the sun rises
  black  air 3 C, dew point -9 C, clear and calm: the surface is under 0 C but above the frost point, so nothing forms

The card's big text is the clock; the note under it is the model's mode and amount. The glass is the board's own QML
(`glass_quick/frost.qml`, `GlassEffect.qml`, `ice.frag`, `dew_*.frag`), so what these frames show is what a card draws.
"""
import argparse
import importlib.util
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_ARGV, sys.argv = sys.argv[1:], sys.argv[:1]
HERE = Path(__file__).resolve().parent / 'glass_quick'
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _nofront import accessory, quiet  # noqa: E402
MODEL_PATH = Path(__file__).resolve().parent.parent / 'lib' / 'ui' / 'dewfrost.py'
#: Kept in step with `weatherfeed.AUTO_ICE_MOST`, `AUTO_DEW_MOST` and `FROZEN_DEW_FROST`.
AUTO_ICE_MOST, AUTO_DEW_MOST, FROZEN_DEW_FROST = 1.0, 1.0, 0.55


def loadModel():
	spec = importlib.util.spec_from_file_location('dewfrost_model', MODEL_PATH)
	module = importlib.util.module_from_spec(spec)
	sys.modules[spec.name] = module
	spec.loader.exec_module(module)
	return module


M = loadModel()
Weather, State = M.Weather, M.State


def sunAltitude(hour: float) -> float:
	"""A simple mid-latitude sun: 0 at 06:00 and 18:00, 60 degrees at noon, -60 at midnight."""
	return 60.0 * math.sin(math.radians((hour % 24.0 - 6.0) * 15.0))


def clearSky(cloudLow=0.0, cloudMid=0.0, cloudHigh=0.0) -> float:
	return (1.0 - M.CLOUD_LOW * cloudLow / 100.0) * (1.0 - M.CLOUD_MID * cloudMid / 100.0) * (1.0 - M.CLOUD_HIGH * cloudHigh / 100.0)


def shortwave(hour: float, cloudLow=0.0, cloudMid=0.0, cloudHigh=0.0) -> float:
	alt = sunAltitude(hour)
	if alt <= 0:
		return 0.0
	return 800.0 * math.sin(math.radians(alt)) ** 0.9 * clearSky(cloudLow, cloudMid, cloudHigh)


def makeWeather(hour, air, dewPoint, cloudLow=0.0, cloudMid=0.0, cloudHigh=0.0, wind=0.0, **extra):
	return Weather(air=air, dewPoint=dewPoint, cloudLow=cloudLow, cloudMid=cloudMid, cloudHigh=cloudHigh, wind=wind,
	               sunAltitude=sunAltitude(hour), shortwave=shortwave(hour, cloudLow, cloudMid, cloudHigh), **extra)


SCENARIOS = {
	'dew': dict(start=18.0, hours=12.0, sky='night',
	            title='dew building overnight  ·  clear, calm, air 8 °C, dew point 7 °C',
	            weather=lambda hour: makeWeather(hour, 8.0, 7.0)),
	'frost': dict(start=6.0, hours=4.0, sky='day',
	              title='hoar frost burning off  ·  clear sunrise, air +2 °C',
	              pre=dict(hours=10.0, start=20.0, weather=lambda hour: makeWeather(hour, -5.0, -6.0)),
	              weather=lambda hour, f=0.0: makeWeather(hour, 2.0, -1.0, wind=0.5)),
	'black': dict(start=22.0, hours=8.0, sky='night',
	              title='black frost  ·  air 3 °C, dew point −9 °C  ·  surface under 0 °C, too dry: nothing forms',
	              weather=lambda hour: makeWeather(hour, 3.0, -9.0)),
}


def amounts(model, state, cond):
	"""The same mapping `glassquick.cardCoat` does for a card with `dew: auto` and `ice: auto`."""
	mode = model.mode(state, cond)
	water, ice = state.water, state.ice
	dew = freeze = frost = 0.0
	if mode == 'frozen dew' and water > 0.0:
		dew, freeze, frost = AUTO_DEW_MOST * water, ice / water, AUTO_DEW_MOST * ice * FROZEN_DEW_FROST
	elif mode == 'hoar':
		frost = AUTO_ICE_MOST * ice
		dew = AUTO_DEW_MOST * max(0.0, water - ice)   # meltwater shows as wet beads
	elif mode == 'dew':
		dew = AUTO_DEW_MOST * water
	return mode, dew, freeze, frost


def note(model, state, cond):
	mode, dew, freeze, frost = amounts(model, state, cond)
	amount = max(dew, frost)
	if mode == 'black frost':
		return 'black frost'
	if mode == 'none':
		return 'dry'
	if mode == 'hoar':
		return f'hoar → wet {dew:.2f}' if dew > 0.02 else f'hoar {frost:.2f}'
	return f'{mode} {amount:.2f}'


def clock(hour: float) -> str:
	hour %= 24.0
	return f'{int(hour):02d}:{int(round((hour - int(hour)) * 60)) % 60:02d}'


def timeline(scenario, frames: int):
	"""Yield `(when, state, cond, amounts)` from the scenario's evening or pre-roll through the end of its clip."""
	info = SCENARIOS[scenario]
	state = State()
	if info.get('pre'):
		pre = info['pre']
		steps = int(pre['hours'] * 60 / 5)
		for i in range(steps):
			hour = pre['start'] + i * 5 / 60.0
			state = M.step(state, pre['weather'](hour), 5)
	dt = info['hours'] * 60.0 / max(1, frames - 1)
	for i in range(frames):
		when = info['start'] + info['hours'] * i / max(1, frames - 1)
		fraction = i / max(1, frames - 1)
		weather = info['weather'](when) if not info.get('pre') else info['weather'](when, fraction)
		if i > 0:
			state = M.step(state, weather, dt)
		cond = M.conditions(weather)
		yield when, state, cond, amounts(M, state, cond)


def skyPicture(kind: str, w: int, h: int, path: Path):
	import numpy as np
	from PySide6.QtGui import QImage
	y, x = np.mgrid[0:h, 0:w].astype(np.float32)
	u, v = x / w, y / h
	if kind == 'day':
		img = np.stack([0.34 + 0.36 * v, 0.52 + 0.30 * v, 0.86 - 0.04 * v], -1)
		rng = np.random.default_rng(7)
		for _ in range(26):
			cx, cy, r = rng.random(), rng.random() * 0.9, 0.05 + rng.random() * 0.13
			b = np.exp(-(((u - cx) ** 2) * (w / h) ** 2 + (v - cy) ** 2) / (2 * r * r))[..., None]
			img = img * (1 - 0.55 * b) + np.array([0.97, 0.95, 0.92], np.float32) * 0.55 * b
		# the rising sun low on one side
		img += np.exp(-((u - 0.86) ** 2 * (w / h) ** 2 + (v - 0.62) ** 2) / (2 * 0.11 ** 2))[..., None] * np.array([1.0, 0.86, 0.62], np.float32) * 0.8
	else:
		img = np.stack([0.04 + 0.05 * v, 0.06 + 0.08 * v, 0.16 + 0.20 * v], -1)
		rng = np.random.default_rng(5)
		for _ in range(500):
			img[int(rng.integers(0, h)), int(rng.integers(0, w))] += 0.4 + 0.6 * rng.random()
		img += np.exp(-((x - w * 0.8) ** 2 + (y - h * 0.3) ** 2) / (2 * 60 ** 2))[..., None] * np.array([1.0, 0.9, 0.7], np.float32) * 0.9
	px = np.ascontiguousarray((np.clip(img, 0, 1) * 255).astype(np.uint8))
	QImage(px.data, w, h, w * 3, QImage.Format.Format_RGB888).copy().save(str(path))


def main() -> int:
	p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	p.add_argument('--scenario', choices=list(SCENARIOS), default='dew')
	p.add_argument('--size', default='1280x520', help='logical px')
	p.add_argument('--api', choices=['metal', 'opengl', 'vulkan', 'd3d11'])
	p.add_argument('--out', help='a still PNG at --time')
	p.add_argument('--time', type=float, default=None, help='local clock hour for the still, 0..24 (e.g. 5 for 05:00; default: the end)')
	p.add_argument('--frames', help='a directory for the clip frames (and DIR/dewfrost-<scenario>.mp4)')
	p.add_argument('--count', type=int, default=64, help='frames in the clip or still sequence')
	p.add_argument('--fps', type=int, default=12)
	p.add_argument('--seed', type=float, default=3)
	args = p.parse_args(_ARGV)
	if args.api:
		os.environ['QSG_RHI_BACKEND'] = args.api
	from PySide6.QtCore import QUrl
	from PySide6.QtGui import QColor, QGuiApplication
	from PySide6.QtQuick import QQuickView

	app = QGuiApplication(sys.argv)
	accessory()
	w, h = (int(v) for v in args.size.lower().split('x'))
	info = SCENARIOS[args.scenario]
	sky = Path(tempfile.mkdtemp()) / 'sky.png'
	skyPicture(info['sky'], w, h, sky)
	view = QQuickView()
	view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
	view.setSource(QUrl.fromLocalFile(str(HERE / 'frost.qml')))
	if view.status() != QQuickView.Status.Ready:
		print('QML errors:', [e.toString() for e in view.errors()])
		return 2
	root = view.rootObject()

	def pump(seconds):
		t = time.time()
		while time.time() - t < seconds:
			app.processEvents()

	def show(when, state, cond, amount):
		mode, dew, freeze, frost = amount
		root.setProperty('skySource', QUrl.fromLocalFile(str(sky)).toString())
		root.setProperty('skyColor', '#ffffff' if info['sky'] == 'day' else '#8ea4cc')
		root.setProperty('amounts', [frost] * 4)
		root.setProperty('dew', dew)
		root.setProperty('dewFreeze', freeze)
		root.setProperty('dewSun', max(0.0, min(1.0, cond.sun)))
		root.setProperty('iceSun', max(0.0, min(1.0, cond.sun)))
		root.setProperty('labels', [clock(when)] * 4)
		root.setProperty('notes', [note(M, state, cond)] * 4)
		root.setProperty('title', info['title'] + f'   ·   {clock(when)}')
		root.setProperty('seed', args.seed)
		root.setProperty('rain', 0.0)

	root.setProperty('cardW', (w - 30 - 24 * 4) / 4)
	root.setProperty('cardH', h - 110)
	root.setProperty('cardR', 40)
	root.setProperty('scale_', max(0.6, min(2.0, ((w - 30 - 24 * 4) / 4) / 200)))
	root.setProperty('skyColor', '#ffffff' if info['sky'] == 'day' else '#8ea4cc')
	quiet(view)
	view.resize(w, h)
	view.show()
	pump(0.7)

	frames = list(timeline(args.scenario, args.count))
	if args.out:
		pick = frames[-1] if args.time is None else min(frames, key=lambda f: abs((f[0] % 24.0) - args.time % 24.0))
		show(*pick)
		pump(0.9)
		view.grabWindow().save(args.out)
		print('saved', args.out, 'at', clock(pick[0]))
	if args.frames:
		out = Path(args.frames)
		out.mkdir(parents=True, exist_ok=True)
		for i, (when, state, cond, amount) in enumerate(frames):
			show(when, state, cond, amount)
			pump(0.08)
			view.grabWindow().save(str(out / f'f{i:04d}.png'))
			print(json.dumps({'i': i, 'when': clock(when), 'mode': amount[0], 'dew': round(amount[1], 3), 'ice': round(amount[3], 3), 'water': round(state.water, 3), 'stage': state.stage}))
		if shutil.which('ffmpeg'):
			clip = out / f'dewfrost-{args.scenario}.mp4'
			subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-framerate', str(args.fps), '-i', str(out / 'f%04d.png'),
			                '-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(clip)])
			print('clip', clip)
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
