"""The text looks on the GPU (`lib/ui/textlooks/gpu.py`, `cloudgpu.py`): cloud matches the CPU picture; skipped without wgpu.

The CPU tests need no GPU; these skip cleanly when `wgpu` or an adapter is missing (`gpu.available()` is quietly False).
"""
import numpy as np
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib.ui import textlooks
from LevityDash.lib.ui.textlooks import cloud, cloudgpu
from LevityDash.lib.ui.textlooks import gpu as lookgpu

GPU = lookgpu.available()
needsGpu = pytest.mark.skipif(not GPU, reason='wgpu or a GPU adapter is not available')


def _mask() -> np.ndarray:
	"""A small two-blob silhouette (a clock's dots), 190 x 230, px 120."""
	w, h = 190, 230
	image = QImage(w, h, QImage.Format.Format_Alpha8)
	image.fill(0)
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	painter.setBrush(QColor(255, 255, 255))
	painter.setPen(Qt.PenStyle.NoPen)
	painter.drawEllipse(QPointF(w * 0.34, h * 0.36), 26.0, 26.0)
	painter.drawEllipse(QPointF(w * 0.64, h * 0.62), 32.0, 24.0)
	painter.end()
	return np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())[:, :w].astype(np.float32) / 255


SETTINGS = {name: setting[0] for name, setting in cloud.SETTINGS.items()}
CASES = [
	('default', {}),
	('puff', {'puff': 1.4}),
	('detail', {'detail': 0.05}),
	('wisps', {'wisps': 0.0}),
	('softness', {'softness': 0.9}),
	('shade', {'shade': 0.1}),
	('storm', {'storm': 1.0}),
]


def _cpu(mask, settings, light=None):
	canvas = textlooks.Canvas(mask.copy(), 120.0, (1.0, 1.0, 1.0), light or textlooks.Lit(), 1)
	return cloud.render(canvas, **settings)


def _gpu(mask, settings, light=None):
	canvas = textlooks.Canvas(mask.copy(), 120.0, (1.0, 1.0, 1.0), light or textlooks.Lit(), 1)
	return cloudgpu.render_gpu(canvas, **settings)


@needsGpu
@pytest.mark.parametrize('label, changed', CASES, ids=[c[0] for c in CASES])
def test_cloud_gpu_matches_the_cpu_picture(label, changed):
	mask = _mask()
	settings = {**SETTINGS, **changed}
	truth = _cpu(mask, settings)
	out = _gpu(mask, settings)
	assert out.shape == truth.shape == (*mask.shape, 4)
	assert out.dtype == np.float32 and np.isfinite(out).all()
	assert out.min() >= -1e-4 and out.max() <= 1.0 + 1e-4
	# the same cloud: small float and rounding differences only, the same coverage
	diff = np.abs(out - truth)
	assert diff.mean() < 0.01, f'{label}: mean abs diff {diff.mean():.4f}'
	assert diff.max() < 0.45, f'{label}: max abs diff {diff.max():.3f}'
	opaque_cpu, opaque_gpu = (truth[..., 3] > 0.5).mean(), (out[..., 3] > 0.5).mean()
	assert opaque_cpu > 0.02
	assert abs(opaque_gpu - opaque_cpu) < 0.01, f'{label}: opaque share {opaque_gpu:.3f} vs {opaque_cpu:.3f}'
	# premultiplied ink: rgb never past alpha; no opaque black bite
	assert (out[..., :3] <= out[..., 3:] + 1e-4).all()
	assert not ((out[..., 3] > 0.99) & (out[..., :3].max(axis=-1) < 0.02)).any()


@needsGpu
def test_cloud_gpu_is_deterministic_for_a_seed():
	mask = _mask()
	first = _gpu(mask, SETTINGS)
	second = _gpu(mask, SETTINGS)
	assert np.array_equal(first, second)


@needsGpu
def test_cloud_gpu_follows_the_light():
	mask = _mask()
	day = _gpu(mask, SETTINGS, textlooks.Lit())
	night = _gpu(mask, SETTINGS, textlooks.Lit((0.5, -0.62, 0.6), (0.78, 0.84, 1.0), (0.59, 0.73, 1.0), 0.0, 0.0))
	opaque = day[..., 3] > 0.5
	assert opaque.any()
	assert np.abs(day[opaque][:, :3] - night[opaque][:, :3]).mean() > 0.02


@needsGpu
def test_cloud_gpu_settings_are_read():
	mask = _mask()
	base = _gpu(mask, SETTINGS)
	storm = _gpu(mask, {**SETTINGS, 'storm': 1.0})
	wispy = _gpu(mask, {**SETTINGS, 'wisps': 0.0})
	assert not np.array_equal(base, storm)
	assert not np.array_equal(base, wispy)


# -- the soft looks (moss, snow, wool, wind) --

from LevityDash.lib.ui.textlooks import moss, mossgpu, snow, snowgpu, wind, windgpu, wool, woolgpu


def _look(mask, module, settings, light=None):
	canvas = textlooks.Canvas(mask.copy(), 120.0, (1.0, 1.0, 1.0), light or textlooks.Lit(), 1)
	return module.render(canvas, **settings)


def _look_gpu(mask, gpuModule, settings, light=None):
	canvas = textlooks.Canvas(mask.copy(), 120.0, (1.0, 1.0, 1.0), light or textlooks.Lit(), 1)
	return gpuModule.render_gpu(canvas, **settings)


SOFT = [
	('moss', moss, mossgpu, {}),
	('snow', snow, snowgpu, {}),
	('wool', wool, woolgpu, {}),
	('wind', wind, windgpu, {}),
]


@needsGpu
@pytest.mark.parametrize('name, module, gpuModule, changed', SOFT, ids=[s[0] for s in SOFT])
def test_soft_look_gpu_matches_the_cpu_picture(name, module, gpuModule, changed):
	mask = _mask()
	settings = {**{k: v[0] for k, v in module.SETTINGS.items()}, **changed}
	truth = _look(mask, module, settings)
	out = _look_gpu(mask, gpuModule, settings)
	assert out.shape == truth.shape == (*mask.shape, 4)
	assert out.dtype == np.float32 and np.isfinite(out).all()
	assert out.min() >= -1e-4 and out.max() <= 1.0 + 1e-4
	diff = np.abs(out - truth)
	assert diff.mean() < 0.01, f'{name}: mean abs diff {diff.mean():.4f}'
	assert diff.max() < 0.45, f'{name}: max abs diff {diff.max():.3f}'
	opaque_cpu, opaque_gpu = (truth[..., 3] > 0.5).mean(), (out[..., 3] > 0.5).mean()
	assert opaque_cpu > 0.02
	assert abs(opaque_gpu - opaque_cpu) < 0.01, f'{name}: opaque share {opaque_gpu:.3f} vs {opaque_cpu:.3f}'
	assert (out[..., :3] <= out[..., 3:] + 1e-4).all()
	assert not ((out[..., 3] > 0.99) & (out[..., :3].max(axis=-1) < 0.02)).any()


@needsGpu
@pytest.mark.parametrize('name, module, gpuModule, changed', SOFT, ids=[s[0] for s in SOFT])
def test_soft_look_gpu_is_deterministic_for_a_seed(name, module, gpuModule, changed):
	mask = _mask()
	settings = {**{k: v[0] for k, v in module.SETTINGS.items()}, **changed}
	first = _look_gpu(mask, gpuModule, settings)
	second = _look_gpu(mask, gpuModule, settings)
	assert np.array_equal(first, second)


@needsGpu
@pytest.mark.parametrize('name, module, gpuModule, changed', SOFT, ids=[s[0] for s in SOFT])
def test_soft_look_gpu_follows_the_light(name, module, gpuModule, changed):
	mask = _mask()
	settings = {**{k: v[0] for k, v in module.SETTINGS.items()}, **changed}
	day = _look_gpu(mask, gpuModule, settings, textlooks.Lit())
	night = _look_gpu(mask, gpuModule, settings, textlooks.Lit((0.5, -0.62, 0.6), (0.78, 0.84, 1.0), (0.59, 0.73, 1.0), 0.0, 0.0))
	opaque = day[..., 3] > 0.5
	assert opaque.any()
	assert np.abs(day[opaque][:, :3] - night[opaque][:, :3]).mean() > 0.02


@needsGpu
@pytest.mark.parametrize('name, module, gpuModule, changed', SOFT, ids=[s[0] for s in SOFT])
def test_soft_look_gpu_settings_are_read(name, module, gpuModule, changed):
	mask = _mask()
	base = {k: v[0] for k, v in module.SETTINGS.items()}
	first = _look_gpu(mask, gpuModule, base)
	key = next(k for k, v in module.SETTINGS.items() if v[0] > v[1])
	other = _look_gpu(mask, gpuModule, {**base, key: base[key] + 0.3 if base[key] + 0.3 <= module.SETTINGS[key][2] else base[key] - 0.3})
	assert not np.array_equal(first, other)
