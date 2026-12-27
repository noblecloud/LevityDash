"""`lava-ice` on the ordinary board: pictures made by a worker (`frontends/PySide/thermalpicture.py`, `thermalgpu.py`)."""
import json
import time
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QObject, QTimer, Signal
from unitcorn.temperature import Fahrenheit

from LevityDash.lib.ui.frontends.PySide import thermalgpu


# -- the shaders, adapted --

@pytest.mark.parametrize('look', ['lava', 'ice'])
def test_the_shaders_are_adapted_and_every_sampler_has_a_picture(look):
	source = (thermalgpu.LAVA_QUICK / 'shaders' / f'{look}.frag').read_text()
	code, samplers = thermalgpu.adapt(source)
	assert 'sampler2D ' not in code and ' texture(' not in code and 'over(' in code
	assert {name for name, _ in samplers} == {'ground', *thermalgpu.PICTURES[look]}


def test_the_uniform_block_is_laid_out_as_std140_does():
	made = thermalgpu.fields('uniform buf {\n mat4 m;\n float a; // one\n vec2 b;\n float c;\n vec4 d;\n};')
	assert made == [('m', 16, 0), ('a', 1, 64), ('b', 2, 72), ('c', 1, 80), ('d', 4, 96)]
	data = np.frombuffer(thermalgpu.pack(made, {'a': 2, 'b': (3, 4), 'd': (5, 6, 7, 8)}), np.float32)
	assert data[16] == 2 and list(data[18:20]) == [3, 4] and list(data[24:]) == [5, 6, 7, 8]


@pytest.mark.parametrize('look', ['lava', 'ice'])
def test_every_setting_of_the_shader_has_a_value(look):
	settings = thermalgpu.defaults((thermalgpu.LAVA_QUICK / f'{look.capitalize()}.qml').read_text())
	values = thermalgpu.uniforms(look, settings, 12.0, [[0.7, 1.17]])
	names = {name for name, _, _ in thermalgpu.fields((thermalgpu.LAVA_QUICK / 'shaders' / f'{look}.frag').read_text())}
	assert names - set(values) == {'qt_Matrix', 'qt_Opacity'}


def test_a_drop_runs_down_and_falls():
	hanging, fallen = thermalgpu.drip(0.6, 0.27, 0.04), thermalgpu.drip(0.9, 0.27, 0.04)
	assert hanging['stretch'] == 0 and hanging['L'] > 0.1 and fallen['stretch'] > 0 and fallen['fall'] > 0.27


def test_drawn_for_real_and_clear_where_nothing_changed(tmp_path):
	if not thermalgpu.available():
		pytest.skip('no wgpu')
	import sys
	sys.path.append(str(thermalgpu.LAVA_QUICK))
	import bakery
	try:
		renderer = thermalgpu.Renderer()
	except Exception as error:  # noqa: BLE001
		pytest.skip(f'no GPU for wgpu: {error}')
	folder = bakery.make(bakery.job(98, look='lava'), tmp_path)
	about = json.loads((folder / 'about.json').read_text())
	ground = np.full((120, 176, 4), (40, 50, 90, 255), np.uint8)
	picture = renderer.draw('a', 'lava', str(folder), ground, 1, 3.0, about['hang'], about['props'])
	assert picture.shape == ground.shape and picture[2, 2, 3] < 20
	hot = picture[picture[..., 3] > 250]
	assert len(hot) > 1000 and hot[:, 0].mean() > 2 * hot[:, 2].mean()
	assert (picture[..., :3] <= picture[..., 3:]).all()   # premultiplied


# -- on a label, without a GPU or a baking process --

class _Bakery(QObject):
	ready = Signal(str, object)
	failed = Signal(str, str)

	def want(self, slot, number, unit, look, sign='°'):
		made = {'look': look, 'text': f'{number}{sign}', 'folder': f'{look}{number}', 'props': {}, 'hang': [], 'ink': [0.6, 2.0]}
		QTimer.singleShot(0, self, lambda: self.ready.emit(slot, made))

	def forget(self, slot):
		pass

	def stop(self):
		pass


@pytest.fixture
def label(dashboard, monkeypatch):
	from LevityDash.lib.ui.frontends.PySide import thermalpicture
	from LevityDash.lib.ui.frontends.PySide.Modules import Panel
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Label import Label

	class Renderer:
		description = 'a test'
		fails = False

		def draw(self, slot, look, folder, ground, *_):
			if Renderer.fails:
				raise RuntimeError('no')
			drawn.append(folder)
			return np.full_like(ground, 255)

		def forget(self, slot):
			pass
	drawn = []
	monkeypatch.setattr(thermalgpu, 'Renderer', Renderer)
	monkeypatch.setattr(thermalgpu, 'available', lambda: True)
	values = thermalpicture._Values()
	values.bakery = _Bakery(values)
	values.bakery.ready.connect(values._ready)
	monkeypatch.setattr(thermalpicture, '_values', values)
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '50%', 'height': '40%'})
	box.state = {'items': [{'type': 'text', 'text': '98°', 'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}, 'lava-ice': True, 'change-animation': 'none'}]}
	text = next(item for item in box.childItems() if isinstance(item, Label)).textBox

	def put(degrees):
		text._valueAccessor, text._textAccessor = lambda: Fahrenheit(float(degrees)), lambda: f'{degrees}°'
		text.updateTransform(reason='test')
		assert thermalpicture.wait(dashboard.app, 10)
	yield SimpleNamespace(text=text, put=put, values=values, drawn=drawn, renderer=Renderer, app=dashboard.app, module=thermalpicture)
	thermalpicture.stop()
	values.close()
	dashboard.scene.removeItem(box)


def test_hot_is_lava_and_mild_gives_the_letters_back(label):
	label.put(98)
	value = label.values.values[id(label.text)]
	assert label.text.opacity() == 0 and label.text._lavaIceUp and value.shown.opacity() == 1
	assert label.values.frames.isActive()   # lava moves
	label.put(60)
	assert label.text.opacity() == 1 and not label.text._lavaIceUp and not label.values.values and not label.values.frames.isActive()


def test_ice_is_drawn_once(label):
	label.put(20)
	assert label.drawn and not label.values.frames.isActive()
	count, end = len(label.drawn), time.monotonic() + 0.4
	while time.monotonic() < end:
		label.app.processEvents()
	assert len(label.drawn) == count


def test_a_new_number_replaces_the_one_before(label):
	label.put(98)
	before = label.values.values[id(label.text)].shown
	label.put(99)
	value = label.values.values[id(label.text)]
	assert value.shown is not before and value.leaving is None and value.shownFolder == 'lava99' and label.text.opacity() == 0


def test_it_waits_for_a_change_animation(label, monkeypatch):
	"""While the digits roll, the outline is a piece of the number: the place would be wrong and the animation gives the text its opacity back."""
	moving = [True]
	monkeypatch.setattr(label.module, '_moving', lambda item: moving[0])
	label.text._valueAccessor, label.text._textAccessor = lambda: Fahrenheit(20.0), lambda: '20°'
	label.text.updateTransform(reason='test')
	end = time.monotonic() + 0.3
	while time.monotonic() < end:
		label.app.processEvents()
	assert not label.drawn and label.text.opacity() == 1
	moving[0] = False
	assert label.module.wait(label.app, 10) and label.drawn and label.text.opacity() == 0


def test_a_failing_gpu_leaves_the_label_as_it_was(label):
	label.renderer.fails = True
	label.put(98)
	assert label.text.opacity() == 1 and label.values.broken and not label.values.values
