"""The dew and frost playground (`devtools/dew_playground.py`): the real model drives the scenario buttons and the QML loads clean.

The window itself (a Qt Quick view in a widget splitter) is exercised by `dew_playground.py --selftest`; the model, scenario
scripts and settings tests stay fast. The look is checked on the real shaders through an offscreen `QQuickRenderControl` (RHI,
no window shown); those checks skip when the machine has no GPU scene graph backend.
"""
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip('PySide6')
np = pytest.importorskip('numpy')
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src' / 'LevityDash' / 'devtools'))
import dew_playground as dp  # noqa: E402

REQUIRED = ('clear-calm', 'overcast', 'windy', 'air-frost', 'black-frost', 'heavy-hoar', 'dry-spread', 'frost-sunrise',
            'grey-still', 'dew-sunrise', 'rain', 'missing', 'frost-overcast')


def test_constants_match_weatherfeed():
	from LevityDash.lib.ui import weatherfeed
	assert dp.AUTO_ICE_MOST == weatherfeed.AUTO_ICE_MOST == 1.0    # full frosting at a heavy hoar
	assert dp.AUTO_DEW_MOST == weatherfeed.AUTO_DEW_MOST == 1.0    # full fine mist at a heavy dew
	assert dp.FROZEN_DEW_FROST == weatherfeed.FROZEN_DEW_FROST == 0.0
	assert weatherfeed.DEW_EVERY == 60.0


def test_the_briefs_cases_are_all_buttons():
	assert list(dp.SCENARIOS) == list(REQUIRED)
	for name, info in dp.SCENARIOS.items():
		assert info['label'] and info['title'], name
		assert dp.START <= info['hour'] <= dp.END, name
		program = dp.scenarioProgram(name)
		assert program and program[0]['from'] == dp.START, name


@pytest.mark.parametrize('name', REQUIRED)
def test_each_scenario_reaches_its_verdict_and_mode(name):
	info = dp.SCENARIOS[name]
	result = dp.evaluate(dp.scenarioProgram(name), info['hour'])
	assert result.cond.verdict == info['verdict'], (name, result.cond.reason)
	assert result.mode == info['mode'], name


def test_the_amounts_on_the_glass_follow_the_model():
	dewy = dp.evaluate(dp.scenarioProgram('clear-calm'), 29.5)
	assert dewy.glass[0] == pytest.approx(dp.AUTO_DEW_MOST) and dewy.glass[2] == 0.0      # heavy dew covers the pane, no frost
	hoar = dp.evaluate(dp.scenarioProgram('heavy-hoar'), 29.5)
	assert hoar.glass[2] == pytest.approx(dp.AUTO_ICE_MOST) and hoar.glass[0] == 0.0
	for name in ('overcast', 'windy', 'black-frost', 'dry-spread', 'rain'):
		result = dp.evaluate(dp.scenarioProgram(name), dp.SCENARIOS[name]['hour'])
		assert result.glass == (0.0, 0.0, 0.0), name
		assert result.state.water == 0.0, name
	black = dp.evaluate(dp.scenarioProgram('black-frost'), 29.5)
	assert black.mode == 'black frost' and black.state.ice == 0.0 and black.glass == (0.0, 0.0, 0.0)
	missing = dp.evaluate(dp.scenarioProgram('missing'), 29.5)
	assert missing.cond.cap == pytest.approx(0.5) and 0.0 < missing.glass[0] <= dp.AUTO_DEW_MOST * 0.5 + 1e-6
	rain = dp.evaluate(dp.scenarioProgram('rain'), 29.5)
	assert rain.rain > 0.4 and rain.mode == 'none'


def test_frost_burns_off_through_wet_beads_but_stays_under_overcast():
	wet = dp.evaluate(dp.scenarioProgram('frost-sunrise'), 32.0)
	assert wet.mode == 'dew' and wet.state.ice == 0.0 and wet.state.liquid > 0.1 and wet.glass[0] > 0.0
	gone = dp.evaluate(dp.scenarioProgram('frost-sunrise'), 34.0)
	assert gone.mode == 'none' and gone.state.water == 0.0
	early = dp.evaluate(dp.scenarioProgram('frost-overcast'), 30.0)
	stays = dp.evaluate(dp.scenarioProgram('frost-overcast'), 33.0)
	assert early.mode == 'hoar' and stays.mode == 'hoar'
	assert stays.state.ice == pytest.approx(early.state.ice) and stays.glass[2] > 0.2


def test_grey_still_morning_keeps_more_than_a_sunny_one():
	earlyGrey = dp.evaluate(dp.scenarioProgram('grey-still'), 31.0)
	earlySunny = dp.evaluate(dp.scenarioProgram('dew-sunrise'), 31.0)
	assert earlyGrey.state.water > 1.5 * earlySunny.state.water
	grey = dp.evaluate(dp.scenarioProgram('grey-still'), 31.5)
	sunny = dp.evaluate(dp.scenarioProgram('dew-sunrise'), 31.5)
	assert grey.mode == 'dew' and grey.state.water > 0.2
	assert sunny.mode == 'none' and sunny.state.water == 0.0


def test_a_minute_at_a_time_and_incremental_advance_agree():
	program = dp.scenarioProgram('clear-calm')
	full = dp.evaluate(program, 30.0)
	partial, _ = dp.advance(program, 24.0)
	later = dp.evaluate(program, 30.0, state=partial, fromHour=24.0)
	assert full.state.water == pytest.approx(later.state.water) and full.mode == later.mode
	assert full.state.minutes == pytest.approx(12 * 60)
	start = dp.evaluate(program, dp.START)
	assert start.state.water == 0.0 and start.state.minutes == 0.0


def test_the_settings_block_round_trips_and_bad_text_is_reported():
	program = dp.scenarioProgram('grey-still')
	text = dp.settingsText(program, 31.0, 'grey-still')
	scenario, hour, back = dp.parseSettings(text)
	assert scenario == 'grey-still' and hour == 31.0
	assert [stage['from'] for stage in back] == [18.0, 30.0]
	assert back[1]['low'] == 40.0 and back[0]['low'] == 0.0
	default_text = dp.settingsText(dp.normalizeProgram(dp.DEFAULTS['stages']), dp.DEFAULTS['hour'], dp.DEFAULTS['scenario'])
	scenario, hour, back = dp.parseSettings(default_text)
	assert scenario == dp.DEFAULTS['scenario'] and hour == dp.DEFAULTS['hour']
	with pytest.raises(ValueError):
		dp.parseSettings('just some words')


def test_readout_has_the_levity_dew_log_fields():
	result = dp.evaluate(dp.scenarioProgram('clear-calm'), 29.5)
	text = dp.readoutText(result)
	for field in ('air=', 'dewPoint=', 'cloudLow=', 'wind=', 'shortwave=', 'surface', 'frostPoint=', 'verdict=',
	              'mode=', 'deposit=', 'cap=', 'water=', 'ice=', 'stage=', 'glass', 'why'):
		assert field in text, field


# -- the look: rendered checks on the real GlassEffect shaders --


class _Rendered:
	"""A QQuickRenderControl scene rendered to an offscreen RHI texture; no window is shown or focused."""

	def __init__(self, qml: str, width: int, height: int):
		from PySide6.QtCore import QSize, QUrl
		from PySide6.QtGui import QRhiColorAttachment, QRhiRenderBuffer, QRhiTexture, QRhiTextureRenderTargetDescription
		from PySide6.QtQml import QQmlComponent, QQmlEngine
		from PySide6.QtQuick import QQuickRenderControl, QQuickRenderTarget, QQuickWindow
		from PySide6.QtWidgets import QApplication
		self.app = QApplication.instance() or QApplication([])
		self._backend = os.environ.get('QT_QUICK_BACKEND')
		os.environ['QT_QUICK_BACKEND'] = 'rhi'
		self.width, self.height = width, height
		self.rc = QQuickRenderControl()
		self.win = QQuickWindow(self.rc)
		self.win.setColor('#000000')
		self.engine = QQmlEngine()
		self.component = QQmlComponent(self.engine)
		self.component.setData(qml.encode(), QUrl.fromLocalFile(str(Path(__file__).with_name('_dew_rendered.qml'))))
		self.root = self.component.create()
		if self.root is None:
			raise AssertionError([e.toString() for e in self.component.errors()])
		self.root.setParentItem(self.win.contentItem())
		self.win.resize(width, height)
		if not self.rc.initialize():
			self.close()
			pytest.skip('no GPU scene graph backend for the rendered shader checks')
		self.rhi = self.rc.rhi()
		self.tex = self.rhi.newTexture(QRhiTexture.Format.RGBA8, QSize(width, height), 1, QRhiTexture.Flag.RenderTarget)
		self.tex.create()
		self.ds = self.rhi.newRenderBuffer(QRhiRenderBuffer.Type.DepthStencil, QSize(width, height), 1, QRhiRenderBuffer.Flag(0))
		self.ds.create()
		attachment = QRhiColorAttachment()
		attachment.setTexture(self.tex)
		desc = QRhiTextureRenderTargetDescription()
		desc.setColorAttachments([attachment])
		desc.setDepthStencilBuffer(self.ds)
		self.target = self.rhi.newTextureRenderTarget(desc)
		self.target.setRenderPassDescriptor(self.target.newCompatibleRenderPassDescriptor())
		self.target.create()
		self.win.setRenderTarget(QQuickRenderTarget.fromRhiRenderTarget(self.target))
		self._readback = None

	def set(self, **props):
		for name, value in props.items():
			self.root.setProperty(name, value)
		self.app.processEvents()

	def grab(self, frames: int = 3):
		from PySide6.QtGui import QRhiReadbackDescription, QRhiReadbackResult
		for _ in range(frames):
			self.rc.beginFrame()
			self.rc.polishItems()
			self.rc.sync()
			self.rc.render()
			self._readback = QRhiReadbackResult()
			batch = self.rhi.nextResourceUpdateBatch()
			batch.readBackTexture(QRhiReadbackDescription(self.tex), self._readback)
			self.rc.commandBuffer().resourceUpdate(batch)
			self.rc.endFrame()
			self.app.processEvents()
		return np.frombuffer(bytes(self._readback.data), np.uint8).reshape(self.height, self.width, 4)[..., :3].astype(float)

	def close(self):
		try:
			self.root.deleteLater()
			self.win.close()
			self.engine.deleteLater()
			self.app.processEvents()
		finally:
			if self._backend is None:
				os.environ.pop('QT_QUICK_BACKEND', None)
			else:
				os.environ['QT_QUICK_BACKEND'] = self._backend


def _qml(source: str) -> str:
	return source.replace('@QML@', dp.QML_DIR.as_uri())


def test_a_grown_card_matches_one_created_at_the_end_value():
	"""Changing dew or dewSun must rebuild the baked bead field (live: false needs scheduleUpdate)."""
	view = _Rendered(_qml('''import QtQuick
import "@QML@" as G
Rectangle { id: r; width: 560; height: 330; color: "#4d5f8c"
	property real v: 0.02
	property real s: 0.0
	Item { id: sky; anchors.fill: parent; Rectangle { anchors.fill: parent; color: "#4d5f8c" } }
	Repeater { model: 2
		G.GlassEffect { x: 15 + index * 270; y: 15; width: 250; height: 300; radius: 28; backdropItem: sky; blur: .012; depth: .14; dispersion: .3; haze: .2; tint: "#0a1221"; tintAmount: .1; color: "#8ea4cc"; dewSeed: 3; dewScale: 1.0
			dew: index === 0 ? r.v : 1.0; dewSun: index === 0 ? r.s : 0.7 }
	}
}'''), 560, 330)
	try:
		view.grab()
		for v, s in ((0.2, 0.15), (0.5, 0.4), (1.0, 0.7)):
			view.set(v=v, s=s)
			view.grab()
		im = view.grab()
	finally:
		view.close()
	left, right = im[25:305, 25:255], im[25:305, 295:525]
	diff = np.abs(left - right)
	assert diff.mean() < 0.5 and (diff.max(-1) > 4).mean() < 0.005, f'grown card differs: mean {diff.mean():.2f}'


def test_the_film_covers_the_whole_pane_from_dew_half():
	view = _Rendered(_qml('''import QtQuick
import "@QML@" as G
Rectangle { id: r; width: 260; height: 300; color: "#4d5f8c"
	property real dew: 0.0
	Item { id: sky; anchors.fill: parent; Rectangle { anchors.fill: parent; color: "#4d5f8c" } }
	G.GlassEffect { x: 20; y: 20; width: 200; height: 240; radius: 16; backdropItem: sky; blur: .012; depth: .14; dispersion: .3; haze: .2; tint: "#0a1221"; tintAmount: .1; color: "#8ea4cc"; dewSeed: 3; dewScale: 1.0; dew: r.dew }
}'''), 260, 300)
	try:
		view.set(dew=0.0)
		dry = view.grab()[20:260, 20:220]
		for dew in (0.5, 0.6, 1.0):
			view.set(dew=dew)
			film = view.grab()[20:260, 20:220]
			diff = np.abs(film - dry).max(-1)[10:-10, 10:-10]
			h, w = diff.shape
			tiles = [diff[i * h // 4:(i + 1) * h // 4, j * w // 4:(j + 1) * w // 4] for i in range(4) for j in range(4)]
			covered = min((tile > 2).mean() for tile in tiles)
			assert diff.mean() > 5 and covered > 0.9, f'dew {dew}: film leaves an uncovered patch ({covered:.2f})'
	finally:
		view.close()


def test_no_stripes_or_rows_at_two_sizes_and_three_seeds():
	view = _Rendered(_qml('''import QtQuick
import "@QML@" as G
Rectangle { id: r; width: 420; height: 440; color: "#4d5f8c"
	property real dew: 0.0
	property real ice: 0.0
	property real seed: 1.0
	property real cardW: 200
	property real cardH: 240
	Item { id: sky; anchors.fill: parent; Rectangle { anchors.fill: parent; color: "#4d5f8c" } }
	G.GlassEffect { x: 20; y: 20; width: r.cardW; height: r.cardH; radius: 16; backdropItem: sky; blur: .012; depth: .14; dispersion: .3; haze: .2; tint: "#0a1221"; tintAmount: .1; color: "#8ea4cc"; dewSeed: r.seed; dewScale: 1.0; iceSeed: r.seed; iceScale: 1.0; dew: r.dew; ice: r.ice }
}'''), 420, 440)
	luma = np.array([0.2126, 0.7152, 0.0722])
	try:
		for cardW, cardH in ((200, 240), (300, 360)):
			for seed in (1.0, 2.0, 3.0):
				for kind in ('dew', 'ice'):
					view.set(dew=0.0, ice=0.0, seed=seed, cardW=float(cardW), cardH=float(cardH))
					view.set(**{kind: 1.0})
					im = view.grab()[20:20 + cardH, 20:20 + cardW]
					L = (im @ luma)[12:-12, 12:-12]
					dx = np.abs(np.diff(L, axis=1)).mean()
					dy = np.abs(np.diff(L, axis=0)).mean()
					assert 0.5 < dx / dy < 2.0, f'{kind} {cardW}x{cardH} seed {seed}: anisotropic {dx:.2f}/{dy:.2f}'
					rowStep = np.abs(np.diff(L.mean(axis=1))).mean()
					colStep = np.abs(np.diff(L.mean(axis=0))).mean()
					assert 0.4 < rowStep / colStep < 2.2, f'{kind} {cardW}x{cardH} seed {seed}: rows or columns band ({rowStep:.2f}/{colStep:.2f})'
					# A clamped grain tile smears the last row/column into a stripe at the bottom/right edge.
					h, w = L.shape
					dxr = np.abs(np.diff(L, axis=1))
					dyr = np.abs(np.diff(L, axis=0))
					assert dxr[:, int(w * 0.80):int(w * 0.95)].mean() > 0.4 * dxr[:, int(w * 0.35):int(w * 0.6)].mean(), f'{kind} {cardW}x{cardH} seed {seed}: vertical stripe at the right edge'
					assert dyr[int(h * 0.82):int(h * 0.95), :].mean() > 0.4 * dyr[int(h * 0.35):int(h * 0.6), :].mean(), f'{kind} {cardW}x{cardH} seed {seed}: horizontal stripe at the bottom edge'
	finally:
		view.close()


def test_the_playground_qml_loads_without_warnings():
	from PySide6.QtCore import QUrl
	from PySide6.QtQuick import QQuickView
	from PySide6.QtWidgets import QApplication
	app = QApplication.instance() or QApplication([])
	view = QQuickView()
	warnings = []
	view.engine().warnings.connect(lambda found: warnings.extend(w.toString() for w in found))
	view.setSource(QUrl.fromLocalFile(str(dp.QML_DIR / 'dew_playground.qml')))
	assert view.status() == QQuickView.Status.Ready, [e.toString() for e in view.errors()]
	assert not view.errors() and not warnings
	root = view.rootObject()
	for name in ('nightSource', 'daySource', 'dayAmount', 'skyColor', 'dew', 'dewFreeze', 'dewSun', 'ice', 'iceSun', 'rain',
	             'clock', 'note', 'title'):
		assert root.property(name) is not None, name
	view.deleteLater()
	app.processEvents()


def test_whole_window_mode_fills_the_preview():
	from PySide6.QtCore import QObject, QUrl
	from PySide6.QtQuick import QQuickView
	from PySide6.QtWidgets import QApplication
	app = QApplication.instance() or QApplication([])
	view = QQuickView()
	view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
	view.resize(820, 560)
	warnings = []
	view.engine().warnings.connect(lambda found: warnings.extend(w.toString() for w in found))
	view.setSource(QUrl.fromLocalFile(str(dp.QML_DIR / 'dew_playground.qml')))
	assert view.status() == QQuickView.Status.Ready, [e.toString() for e in view.errors()]
	root = view.rootObject()
	app.processEvents()
	card = root.findChild(QObject, 'card')
	assert card is not None
	try:
		assert abs(float(root.property('width')) - 820) < 1 and abs(float(root.property('height')) - 560) < 1
		root.setProperty('wholeWindow', True)
		app.processEvents()
		assert card.property('x') == 0 and card.property('y') == 0
		assert card.property('width') == pytest.approx(root.property('width'))
		assert card.property('height') == pytest.approx(root.property('height'))
		assert card.property('radius') == 0
		root.setProperty('wholeWindow', False)
		app.processEvents()
		assert card.property('x') > 0 and card.property('radius') > 0
		assert card.property('width') < root.property('width')
		assert not warnings
	finally:
		view.deleteLater()
		app.processEvents()
