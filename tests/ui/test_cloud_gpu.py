"""The cloud pass in an own GL context (`cloudgpu.py`): the shader it builds from `clouds.frag`, and (with a GL 4.1 context) its pictures."""
import math

import pytest

from LevityDash.lib.ui.frontends.PySide import cloudgpu


def test_one_shader_source_is_adapted_not_copied():
	text = cloudgpu.shaderSource()
	assert text.startswith('#version 410 core')
	assert text.count('#version') == 1 and 'QC_INCLUDE' not in text
	assert text.count('void cloudMain()') == 1 and text.count('void main()') == 1  # the wrapper's; the shader's own was renamed
	assert 'vec4 data1' in text and 'fragColor' in text
	# the body is the file's own, untouched
	body = cloudgpu.SOURCE.read_text().split('QC_INCLUDE "customfrag.glsl"', 1)[1]
	assert body.replace('void main()', 'void cloudMain()') in text


def test_a_shader_without_one_main_is_refused():
	with pytest.raises(RuntimeError):
		cloudgpu.shaderSource('#version 440\nvoid helper() {}\n')


def test_off_unless_asked(monkeypatch):
	monkeypatch.setattr(cloudgpu, '_on', False)
	monkeypatch.setattr(cloudgpu, '_failed', False)
	assert not cloudgpu.enabled()
	assert cloudgpu.render(8, 8, ((8, 8, 1, 50125),) * 4) is None


def _have_gl():
	from PySide6.QtGui import QOffscreenSurface, QOpenGLContext, QSurfaceFormat
	fmt = QSurfaceFormat()
	fmt.setVersion(4, 1)
	fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
	context = QOpenGLContext()
	context.setFormat(fmt)
	if not context.create():
		return False
	surface = QOffscreenSurface()
	surface.setFormat(context.format())
	surface.create()
	ok = context.makeCurrent(surface)
	context.doneCurrent()
	return bool(ok)


@pytest.fixture
def gpu():
	if not _have_gl():
		pytest.skip('no OpenGL 4.1 context here')
	cloudgpu.enable()
	cloudgpu._failed = False
	if not cloudgpu.available():
		pytest.skip('the own cloud context did not come up here')
	yield cloudgpu
	cloudgpu.enable(False)


def _sky(w, h, low=0.7):
	return ((w, h, 1.3, 50125), (0.6, math.radians(50), 1.2, 0.5), (low, 0.0, 0.1, 0.0), (200, 0.15, 0.09, 4.2e5))


def _pixels(image):
	import numpy as np
	return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)[:, :image.width()].copy()  # the QImage may be a temporary


def test_a_cloud_frame_is_premultiplied_and_repeatable(gpu):
	first = gpu.render(64, 36, _sky(64, 36))
	second = gpu.render(64, 36, _sky(64, 36))
	assert (first.width(), first.height()) == (64, 36)
	a = _pixels(first)
	assert a[..., 3].max() > 0, 'a 70% cover has some cloud'
	assert (a[..., :3] <= a[..., 3:]).all(), 'premultiplied: no channel above alpha'
	assert (a == _pixels(second)).all()
	assert set(gpu.lastTimings) >= {'render', 'readback'}


def test_clouds_go_over_the_ground_and_no_cover_leaves_it(gpu):
	from PySide6.QtGui import QColor, QImage
	ground = QImage(64, 36, QImage.Format.Format_RGBA8888_Premultiplied)
	ground.fill(QColor(10, 80, 200))
	frame = gpu.render(64, 36, _sky(64, 36, low=0.0), ground, 'g')
	a = _pixels(frame)
	assert (a[..., 3] == 255).all()
	assert tuple(a[0, 0, :3]) == (10, 80, 200)
	cloudy = _pixels(gpu.render(64, 36, _sky(64, 36, low=0.9), ground, 'g'))
	assert (cloudy[..., :3] != (10, 80, 200)).any()


def test_trails_draw_only_where_a_segment_is(gpu):
	pack = lambda x, y: (x + 1024) * 4096 + y + 1024
	data = ((128, 72, 0 * 4096 + 5, 50125 + 105 * 100000), (0.6, math.radians(40), 1.2, 600 * 10000 + 3000 + 200 + 15), (0.0, 0.0, 0.0, 0.0),
	        (1 + 2000 + 350000 + 100, pack(10, 60), pack(110, 20), 4.2e5))
	image = gpu.renderTrails(128, 72, 1.0, [(data, 12.0, (10, 60, 110, 20))])
	a = _pixels(image)
	assert (image.width(), image.height()) == (128, 72)
	assert a[..., 3].max() > 0
	assert a[0:8, 120:, 3].max() == 0, 'far from the segment nothing is drawn'
	assert (_pixels(gpu.renderTrails(128, 72, 1.0, []))[..., 3] == 0).all()


NAN_SHADER = '#version 440\nQC_INCLUDE "customfrag.glsl"\nvec2 unpackPx(float v) { return vec2(v); }\nvoid main() { float z = data1.x - data1.x; fragColor = vec4(z / z, 0.5, 1.0 / z, -1.0 / z); }\n'


def test_a_nan_or_inf_out_of_the_shader_is_no_cloud(gpu, monkeypatch):
	"""A driver that divides by zero where another does not must not put NaN into the kept sky (it would stay in every later frame)."""
	from PySide6.QtGui import QColor, QImage
	gpu._shutdown()
	monkeypatch.setattr(gpu, '_sourceText', NAN_SHADER)
	try:
		assert gpu.available()
		ground = QImage(16, 9, QImage.Format.Format_RGBA8888_Premultiplied)
		ground.fill(QColor(10, 80, 200))
		for alpha in (1.0, 0.5, 0.5):
			a = _pixels(gpu.renderSky(16, 9, _sky(16, 9), ground, 'nan', alpha))
			assert (a == (10, 80, 200, 255)).all(), 'the ground, untouched, however often it is blended'
		assert (_pixels(gpu.render(16, 9, _sky(16, 9), ground, 'nan')) == (10, 80, 200, 255)).all()
		assert (_pixels(gpu.renderTrails(16, 9, 1.0, []))[..., 3] == 0).all()
	finally:
		gpu._shutdown()  # the next test builds the real shader again


def test_the_context_describes_itself_once(gpu, caplog):
	gpu._shutdown()
	with caplog.at_level('WARNING'):
		assert gpu.available()
	lines = [r.getMessage() for r in caplog.records if 'cloud sky GL' in r.getMessage()]
	assert len(lines) == 1 and 'vendor' in lines[0] and 'shader compile' in lines[0] and 'context 4.' in lines[0]
	assert gpu.info['compile-ms'] >= 0 and gpu.info['renderer']


def test_a_step_over_50_ms_is_named_once_a_minute(gpu, caplog):
	gpu._slowAt.clear()
	with caplog.at_level('WARNING'):
		gpu.slowMs('compose for glass', 10)
		gpu.slowMs('compose for glass', 80)
		gpu.slowMs('compose for glass', 90)
		gpu.slowMs('render', 120)
	messages = [r.getMessage() for r in caplog.records if 'took' in r.getMessage()]
	assert len(messages) == 2 and 'compose for glass took 80 ms' in messages[0] and 'render took' in messages[1]


def test_the_ground_on_the_cpu_matches_the_ground_in_the_shader(gpu):
	import numpy as np
	from PySide6.QtGui import QColor, QImage
	ground = QImage(64, 36, QImage.Format.Format_RGBA8888_Premultiplied)
	ground.fill(QColor(30, 90, 180))
	try:
		a = _pixels(gpu.renderSky(64, 36, _sky(64, 36, low=0.9), ground, 'g', 1.0))
		gpu.setGroundOnCpu(True)
		b = _pixels(gpu.renderSky(64, 36, _sky(64, 36, low=0.9), ground, 'g', 1.0))
	finally:
		gpu.setGroundOnCpu(False)
	assert (a != (30, 90, 180, 255)).any(), 'there are clouds'
	assert np.abs(a.astype(int) - b.astype(int)).max() <= 2
	assert (b[..., 3] == 255).all()


def test_a_trail_picture_of_an_area_is_that_area_of_the_whole(gpu):
	import numpy as np
	pack = lambda x, y: (x + 1024) * 4096 + y + 1024
	data = ((128, 72, 0 * 4096 + 5, 50125 + 105 * 100000), (0.6, math.radians(40), 1.2, 600 * 10000 + 3000 + 200 + 15), (0.0, 0.0, 0.0, 0.0),
	        (1 + 2000 + 350000 + 100, pack(10, 60), pack(110, 20), 4.2e5))
	segment = [(data, 12.0, (10, 60, 110, 20))]
	whole = _pixels(gpu.renderTrails(128, 72, 1.0, segment))
	part = _pixels(gpu.renderTrails(128, 72, 1.0, segment, (0, 10, 120, 60)))
	assert part.shape[:2] == (60, 120)
	assert np.abs(part.astype(int) - whole[10:70, 0:120].astype(int)).max() <= 1, 'the same pixels, only fewer of them'
