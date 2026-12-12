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
