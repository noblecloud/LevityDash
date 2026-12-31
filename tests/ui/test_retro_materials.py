"""Task 69: segment materials (VFD, numitron, plasma, old LCD, bubble LED, LED)."""
import time

import numpy as np
import pytest
import yaml
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib import valuesource
from LevityDash.lib.stateful import StatefulDumper
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro import materials as adapter
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.atlas import atlas as sharedAtlas
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.flipbook import flipbooks
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.item import Retro
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.kinds import blocks as blocksKind
from LevityDash.lib.ui.retro import materials
from LevityDash.lib.ui.retro.materials import common as coreCommon
from LevityDash.lib.ui.retro.materials import sample, vfd
from qolkit import Unset

SIX = ('led', 'vfd', 'numitron', 'plasma', 'lcd', 'bubble-led')


# -- Qt-free material layer -------------------------------------------------------------------

def test_every_material_renders_the_same_16_segment_sample():
	width, height = 120, 200
	lit, unlit = sample.masks('8', width, height)
	for name in SIX:
		paper = materials.paper(name, width, height)
		litPic, ghostPic = materials.render(name, lit, unlit, height)
		pl, pt, pr, pb = materials.padding(name, height)
		shape = (height + pt + pb, width + pl + pr, 4)
		assert paper.shape == litPic.shape == ghostPic.shape == shape, name
		for picture in (paper, litPic, ghostPic):
			assert np.isfinite(picture).all(), name
			# premultiplied RGBA: colour never exceeds alpha
			assert (picture[..., :3] <= picture[..., 3:4] + 1e-4).all(), name
		assert float(litPic[..., 3].max()) > 0.5, name
		assert float(ghostPic[..., 3].max()) > 0.05, name
		assert float(paper[..., 3].max()) > 0.5, name
		assert not np.array_equal(litPic, ghostPic), name


def test_the_six_names_aliases_and_bad_settings():
	assert set(SIX) <= set(materials.names())
	assert {'led-red', 'led-green', 'led-amber'} <= set(materials.names())
	canonical, settings = materials.normalize('led-green', {})
	assert canonical == 'led' and settings['colour'] == '#33ff66'
	with pytest.raises(materials.MaterialError) as error:
		materials.materialFor('nope')
	assert 'vfd' in str(error.value) and 'bubble-led' in str(error.value)
	with pytest.raises(materials.MaterialError):
		materials.normalize('vfd', {'mesh': 2})
	with pytest.raises(materials.MaterialError):
		materials.normalize('vfd', {'sparkles': 0.5})
	with pytest.raises(materials.MaterialError):
		materials.normalize('led', {'colour': '#nothex'})
	# a theme token is resolved by the caller
	seen = []
	canonical, settings = materials.normalize('led', {'colour': '$accent'}, colourResolver=lambda c: seen.append(c) or '#123456')
	assert seen == ['$accent'] and settings['colour'] == '#123456'


def test_room_size_turns_off_mesh_filament_reflection_and_lowers_glow():
	_, close = materials.normalize('vfd', {'mesh': 0.6, 'filament': True, 'glow': 0.5, 'reflection': 0.15}, upClose=True)
	_, room = materials.normalize('vfd', {'mesh': 0.6, 'filament': True, 'glow': 0.5, 'reflection': 0.15}, upClose=False)
	assert close['mesh'] == 0.6 and close['filament'] is True and close['glow'] == 0.5
	assert room['mesh'] == 0.0 and room['filament'] is False and room['reflection'] == 0.0
	assert room['glow'] < close['glow']
	# LCD keeps its ghost and ground up close and across the room
	_, lcdRoom = materials.normalize('lcd', {'shadow': 0.4}, upClose=False)
	assert lcdRoom['background'] == '#c6ccb4' and lcdRoom['shadow'] == 0.4


def test_vfd_mesh_pitch_never_moires_at_1x_or_2x():
	# The pitch is in pixels and never finer than 3.2 px; doubling the size doubles the pitch
	# once the share of height is above that floor, so the grid stays resolvable.
	for px in (20, 48, 72, 96, 144, 192, 288, 360):
		spacing = vfd.mesh_spacing(px)
		assert spacing >= 3.2, px
		mask = vfd.mesh_mask(int(px * 0.62), int(px), px)
		assert mask.shape == (int(px), int(px * 0.62))
		assert 0.0 <= float(mask.min()) and float(mask.max()) <= 1.0
		# every column is either a line or a gap, never a half-tone checkerboard
		assert float(mask.mean()) < 0.5, px
	assert vfd.mesh_spacing(48) == pytest.approx(3.2)
	assert vfd.mesh_spacing(200) == pytest.approx(6.0)


def test_numitron_warms_in_120ms_and_cools_in_400ms():
	width, height = 80, 140
	old = sample.segmentMask('a', width, height)
	new = sample.segmentMask('d', width, height)
	zeros = np.zeros_like(old)
	assert coreCommon.merge_settings(materials.numitron.SETTINGS, {})['warm'] == 0.12
	assert coreCommon.merge_settings(materials.numitron.SETTINGS, {})['cool'] == 0.40

	def brightness(t):
		litPic, _ = materials.transition('numitron', old, new, zeros, height, t)
		pl, pt, pr, pb = materials.padding('numitron', height)
		core = litPic[pt:pt + height, pl:pl + width, 3]
		oldMean = float((core * old).sum() / max(float(old.sum()), 1.0))
		newMean = float((core * new).sum() / max(float(new.sum()), 1.0))
		return oldMean, newMean

	# 60 ms in: the new segment is half warm, the old one is still 85% hot.
	oldEarly, newEarly = brightness(0.15)
	assert oldEarly > newEarly * 1.5, (oldEarly, newEarly)
	# 320 ms in: the new segment is fully warm, the old one is nearly cold.
	oldLate, newLate = brightness(0.80)
	assert newLate > oldLate * 1.8, (oldLate, newLate)
	# at the end the old segment is gone and the new one is full heat
	oldEnd, newEnd = brightness(1.0)
	assert oldEnd < 0.02 and newEnd > 0.5, (oldEnd, newEnd)


def test_blocks_material_look_validates_and_resolves():
	blocks = blocksKind.BLOCKS
	look = blocks.normalizeLook({'material': 'vfd', 'colour': '#7fffd4', 'mesh': 0.6, 'filament': True})
	assert look['material'] == 'vfd' and look['colour'] == '#7fffd4' and look['mesh'] == 0.6
	style = blocks.resolveStyle(look, None, True)
	assert style['material'] == 'vfd' and style['mesh'] == 0.6 and style['filament'] is True
	pad = blocks.cellPad(style)
	assert pad == materials.reach('vfd') and all(v > 0 for v in pad)
	room = blocks.resolveStyle(blocks.normalizeLook({'material': 'vfd', 'mesh': 0.6, 'filament': True}), None, False)
	assert room['mesh'] == 0.0 and room['filament'] is False
	assert blocks.hasTransition(blocks.normalizeLook({'material': 'numitron'})) is True
	assert blocks.hasTransition(blocks.normalizeLook({})) is False
	# a bad material or setting is a RetroError so the item shows an error tile
	for bad in ({'material': 'nope'}, {'material': 'vfd', 'mesh': 9}, {'material': 'vfd', 'sparkles': 1}):
		with pytest.raises(blocksKind.RetroError):
			blocks.normalizeLook(bad)


# -- the shared item with a material ----------------------------------------------------------

class _Source:
	def __init__(self, value=Unset):
		self.value = value
		self.callbacks = []
		self.released = False

	def get(self):
		return self.value

	def subscribe(self, callback):
		self.callbacks.append(callback)
		return lambda: self.callbacks.remove(callback) if callback in self.callbacks else None

	def push(self, value):
		self.value = value
		for callback in list(self.callbacks):
			callback(value)

	def release(self):
		self.released = True


def _stand_in(values):
	sources = {}

	def opener(text, label='', effect=''):
		if text not in sources:
			value = values(text) if callable(values) else values.get(text, Unset)
			sources[text] = _Source(value)
		return sources[text]

	opener.sources = sources
	return opener


def _retro(dashboard, opener=None, **spec):
	if opener is not None:
		valuesource.installStandIn(opener)
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '40%', 'height': '30%'})
	item = {
		'type': 'retro', 'name': 'r', 'kind': 'blocks',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
	}
	item.update(spec)
	sandbox.state = {'items': [item]}
	for _ in range(3):
		dashboard.app.processEvents()
	retro = next(c for c in sandbox.childPanels if isinstance(c, Retro))
	return sandbox, retro


def _paint(retro, width=360, height=220, background=0xFFF4F2ED):
	image = QImage(width, height, QImage.Format.Format_ARGB32)
	image.fill(background)
	painter = QPainter(image)
	retro.drawInto(painter, QRectF(0, 0, width, height))
	painter.end()
	return image


def _done(dashboard, sandbox):
	for item in list(sandbox.childPanels):
		item.delete()
	if sandbox.scene() is not None:
		sandbox.scene().removeItem(sandbox)
	valuesource.installStandIn(None)
	dashboard.app.processEvents()


def _inked(image, background=0xFFF4F2ED):
	paper = QColor(background)
	return sum(1 for x in range(0, image.width(), 2) for y in range(0, image.height(), 2)
	           if image.pixelColor(x, y) != paper)


def test_a_material_look_loads_paints_and_saves_on_the_retro_item(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 72}), key='a.t', format='{:.0f}', cells=2, flaws=0,
	                        detail='close',
	                        look={'material': 'vfd', 'colour': '#7fffd4', 'mesh': 0.6, 'filament': True, 'glow': 0.5})
	try:
		assert retro.look['material'] == 'vfd'
		style = retro._styleFor(retro._kindObj, retro._table, True)
		assert style['material'] == 'vfd' and style['colour'] == '#7fffd4' and style['mesh'] == 0.6
		image = _paint(retro)
		assert _inked(image) > 1000
		# the padded atlas picture is bigger than the cell: the glow is not clipped
		shared = sharedAtlas()
		dashboard.wait_until(lambda: shared.pending == 0, message='material atlas did not settle')
		shared.clear()
		shared.hits = shared.builds = shared.misses = 0
		_paint(retro)
		dashboard.wait_until(lambda: shared.pending == 0 and shared.count > 0, message='material atlas did not bake')
		builds = shared.builds
		# a second paint blits instead of rebuilding
		hits = shared.hits
		_paint(retro)
		assert shared.hits > hits and shared.builds == builds
		saved = yaml.safe_load(yaml.dump(sandbox.state, Dumper=StatefulDumper))['items'][0]
		assert saved['look']['material'] == 'vfd'
		assert saved['look']['colour'] == '#7fffd4' and saved['look']['mesh'] == 0.6
	finally:
		_done(dashboard, sandbox)


def test_a_bad_material_or_setting_becomes_an_error_tile(dashboard):
	from LevityDash.lib.ui.frontends.PySide.Modules.ErrorTile import ErrorTile
	for bad in ({'material': 'nope'}, {'material': 'vfd', 'mesh': 5}):
		sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '30%', 'height': '20%'})
		item = {'type': 'retro', 'kind': 'blocks', 'text': 'OK', 'look': bad,
		        'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}}
		sandbox.state = {'items': [item]}
		for _ in range(4):
			dashboard.app.processEvents()
		try:
			assert [c for c in sandbox.childItems() if isinstance(c, ErrorTile)], bad
		finally:
			for child in list(sandbox.childPanels):
				child.delete()
			if sandbox.scene() is not None:
				sandbox.scene().removeItem(sandbox)


def test_lcd_empty_is_ghost_segments_on_the_pale_ground(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': None}), key='a.t', cells=2, flaws=0,
	                        detail='close', look={'material': 'lcd'})
	try:
		mode, _, prepared, _ = retro._resolved(retro._table, retro._kindObj)
		assert mode == 'empty' and prepared is None
		uses = retro._usesFor('empty', None, retro._table, retro._kindObj)
		assert all(state == 'ghost' for _, state, _ in uses)
		image = _paint(retro)
		assert _inked(image) > 500
		ground = QColor('#c6ccb4')
		pale = sum(1 for x in range(0, image.width(), 3) for y in range(0, image.height(), 3)
		           if abs(image.pixelColor(x, y).red() - ground.red()) < 25
		           and abs(image.pixelColor(x, y).green() - ground.green()) < 25)
		assert pale > 100, pale
	finally:
		_done(dashboard, sandbox)


def test_lcd_stale_fades_its_segments_toward_the_ground_not_the_glass(dashboard):
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 72}), key='a.t', format='{:.0f}', cells=2,
	                        flaws=0, detail='close', look={'material': 'lcd'})
	try:
		fresh = _paint(retro)
		retro._lastSeen = retro._clockNow() - 1000
		retro._checkStale()
		assert retro._stale
		stale = _paint(retro)

		def countNear(image, colour: QColor, tol: int) -> int:
			return sum(1 for x in range(0, image.width(), 2) for y in range(0, image.height(), 2)
			           if abs(image.pixelColor(x, y).red() - colour.red()) <= tol
			           and abs(image.pixelColor(x, y).green() - colour.green()) <= tol
			           and abs(image.pixelColor(x, y).blue() - colour.blue()) <= tol)

		def countDark(image) -> int:
			return sum(1 for x in range(0, image.width(), 2) for y in range(0, image.height(), 2)
			           if max(image.pixelColor(x, y).red(), image.pixelColor(x, y).green(),
			                  image.pixelColor(x, y).blue()) < 95)

		ground = QColor('#c6ccb4')
		assert countNear(fresh, ground, 25) > 100
		# the pale glass stays at the same brightness while the dark segments lighten toward it
		assert countNear(stale, ground, 25) > 0.85 * countNear(fresh, ground, 25)
		assert countDark(fresh) > 80 and countDark(stale) < 0.25 * countDark(fresh)
	finally:
		_done(dashboard, sandbox)


def test_numitron_fade_is_a_baked_pair_flipbook_and_seconds_are_measured(dashboard):
	book = flipbooks()
	book.clear()
	sandbox, retro = _retro(dashboard, _stand_in({'a.t': 12}), key='a.t', format='{:.0f}', cells=2,
	                        flaws=0, detail='close', look={'material': 'numitron'})
	try:
		started = time.perf_counter()
		_paint(retro)
		assert not retro._transitions
		source = retro._source
		source.push(13)
		_paint(retro)
		assert retro._transitions, 'a changed cell did not start a numitron fade'
		transition = next(iter(retro._transitions.values()))
		assert transition['count'] == 10 and transition['duration'] == pytest.approx(0.40, abs=0.01)
		dashboard.wait_until(lambda: book.pending == 0 and book.count > 0, message='numitron flipbook did not bake')
		bakeMs = (time.perf_counter() - started) * 1000
		_paint(retro)
		for item in retro._transitions.values():
			item['start'] -= 10
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.retro.ticker import sharedClock
		sharedClock()._tick()
		assert not retro._transitions
		# the same pair again is a cache hit instead of a re-bake
		hits = book.hits
		source.push(12)
		_paint(retro)
		source.push(13)
		_paint(retro)
		dashboard.wait_until(lambda: book.pending == 0)
		assert book.hits > hits
		assert bakeMs < 5000, bakeMs
	finally:
		_done(dashboard, sandbox)
