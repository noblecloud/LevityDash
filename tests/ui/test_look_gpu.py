"""The text looks on the GPU (`lib/ui/textlooks/gpu.py`, `cloudgpu.py`, `woodgpu.py`, `watergpu.py`, ...): cloud,
wood, the soft looks (snow, moss, wool, wind) and the fluid looks (water, neon, mercury) match their CPU picture;
skipped without wgpu.

The CPU tests need no GPU; these skip cleanly when `wgpu` or an adapter is missing (`gpu.available()` is quietly False).
"""
import numpy as np
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib.ui import textlooks
from LevityDash.lib.ui.textlooks import cloud, cloudgpu, mercury, mercurygpu, neon, neongpu, water, watergpu, wood, woodgpu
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
	# premultiplied ink: rgb never past alpha; no opaque black bite the CPU does not have
	# (mercury's cast shadow under the letters is black by design, so the two share it)
	assert (out[..., :3] <= out[..., 3:] + 1e-4).all()
	black_cpu = ((truth[..., 3] > 0.5) & (truth[..., :3].max(axis=-1) < 0.02)).mean()
	black_gpu = ((out[..., 3] > 0.5) & (out[..., :3].max(axis=-1) < 0.02)).mean()
	assert black_gpu <= black_cpu + 0.0005, f'{label}: opaque black {black_gpu:.4f} vs {black_cpu:.4f}'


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


# -- wood: sticks, twigs, knots, buds and the bed on the GPU (`woodgpu.py`) --

WOOD_SETTINGS = {name: setting[0] for name, setting in wood.SETTINGS.items()}
WOOD_CASES = [
	('default', {}),
	('twigs', {'build': 'twigs'}),
	('bark', {'bark': 1.5}),
	('knots', {'knots': 1.0, 'twigs': 1.0, 'buds': 1.0}),
	('warm', {'warm': 1.0, 'tint': 1.0, 'bundle': 6, 'thick': 0.4, 'bend': 1.0}),
]


def _wood_canvas(mask, light=None):
	return textlooks.Canvas(mask.copy(), 120.0, (1.0, 1.0, 1.0), light or textlooks.Lit(), 1)


@needsGpu
@pytest.mark.parametrize('label, changed', WOOD_CASES, ids=[c[0] for c in WOOD_CASES])
def test_wood_gpu_matches_the_cpu_picture(label, changed):
	mask = _mask()
	settings = {**WOOD_SETTINGS, **changed}
	canvas = _wood_canvas(mask)
	truth = wood.render(canvas, **settings)
	out = woodgpu.render_gpu(canvas, **settings)
	assert out.shape == truth.shape == (*mask.shape, 4)
	assert out.dtype == np.float32 and np.isfinite(out).all()
	assert out.min() >= -1e-4 and out.max() <= 1.0 + 1e-4
	# the same wood: float and 8-bit rounding differences only, the same coverage and silhouette
	diff = np.abs(out - truth)
	assert diff.mean() < 0.002, f'{label}: mean abs diff {diff.mean():.5f}'
	assert diff.max() < 2.5 / 255, f'{label}: max abs diff {diff.max():.5f}'
	opaque_cpu, opaque_gpu = (truth[..., 3] > 0.5).mean(), (out[..., 3] > 0.5).mean()
	assert opaque_cpu > 0.03
	assert abs(opaque_gpu - opaque_cpu) < 0.001, f'{label}: opaque share {opaque_gpu:.4f} vs {opaque_cpu:.4f}'
	# premultiplied ink: rgb never past alpha; no opaque black bite
	assert (out[..., :3] <= out[..., 3:] + 1e-4).all()
	unpremultiplied = out[..., :3] / np.maximum(out[..., 3:], 1e-5)
	assert not ((out[..., 3] > 0.5) & (unpremultiplied.max(axis=-1) < 0.02)).any()


@needsGpu
def test_wood_gpu_is_deterministic_for_a_seed():
	canvas = _wood_canvas(_mask())
	first = woodgpu.render_gpu(canvas, **WOOD_SETTINGS)
	second = woodgpu.render_gpu(canvas, **WOOD_SETTINGS)
	assert np.array_equal(first, second)


@needsGpu
def test_wood_gpu_follows_the_light():
	day = woodgpu.render_gpu(_wood_canvas(_mask(), textlooks.Lit()), **WOOD_SETTINGS)
	night = woodgpu.render_gpu(_wood_canvas(_mask(), textlooks.Lit((0.5, -0.62, 0.6), (0.78, 0.84, 1.0), (0.59, 0.73, 1.0), 0.0, 0.0)), **WOOD_SETTINGS)
	opaque = day[..., 3] > 0.5
	assert opaque.any()
	assert np.abs(day[opaque][:, :3] - night[opaque][:, :3]).mean() > 0.02


@needsGpu
def test_wood_gpu_settings_are_read():
	canvas = _wood_canvas(_mask())
	base = woodgpu.render_gpu(canvas, **WOOD_SETTINGS)
	twigs = woodgpu.render_gpu(canvas, **{**WOOD_SETTINGS, 'build': 'twigs'})
	buds = woodgpu.render_gpu(canvas, **{**WOOD_SETTINGS, 'buds': 1.0, 'twigs': 1.0})
	barkless = woodgpu.render_gpu(canvas, **{**WOOD_SETTINGS, 'bark': 0.0})
	assert not np.array_equal(base, twigs)
	assert not np.array_equal(base, buds)
	assert not np.array_equal(base, barkless)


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


# -- the fluid looks on the same substrate: water, neon, mercury --

def _both(look, gpu_module, mask, settings, light=None, seed=1):
	canvas = textlooks.Canvas(mask.copy(), 120.0, (1.0, 1.0, 1.0), light or textlooks.Lit(), seed)
	return look.render(canvas, **settings), gpu_module.render_gpu(canvas, **settings)


PORTED = [
	('water', water, watergpu, [
		('default', {}),
		('droplets', {'droplets': 1.0, 'wobble': 1.0}),
		('clear', {'body': 0.0, 'gloss': 0.15, 'caustic': 0.2, 'tint': '#aa3311'}),
	]),
	('neon', neon, neongpu, [
		('default', {}),
		('fat', {'tube': 0.07, 'glow': 1.0, 'flicker': 0.8}),
		('outline', {'outline': 1.0, 'ends': 0.0, 'colour': '#ff3366'}),
	]),
	('mercury', mercury, mercurygpu, [
		('default', {}),
		('spilled', {'beads': 1.0, 'contrast': 1.0, 'tint': 1.0, 'ripple': 1.0}),
		('flat', {'contrast': 0.0, 'tint': 0.0, 'ripple': 0.0}),
	]),
]
PORTED_CASES = [
	(f'{name} {label}', look, gpu_module, {**{key: setting[0] for key, setting in look.SETTINGS.items()}, **changed})
	for name, look, gpu_module, cases in PORTED for label, changed in cases
]
PORTED_LOOKS = [(name, look, gpu_module) for name, look, gpu_module, _ in PORTED]


@needsGpu
@pytest.mark.parametrize('label, look, gpu_module, settings', PORTED_CASES, ids=[case[0] for case in PORTED_CASES])
def test_a_ported_look_on_the_gpu_matches_the_cpu_picture(label, look, gpu_module, settings):
	"""The same picture as the CPU look: 8-bit rounding and float order only, the same coverage, premultiplied, no black bite."""
	mask = _mask()
	truth, out = _both(look, gpu_module, mask, settings)
	assert out.shape == truth.shape == (*mask.shape, 4)
	assert out.dtype == np.float32 and np.isfinite(out).all()
	assert out.min() >= -1e-4 and out.max() <= 1.0 + 1e-4
	diff = np.abs(out - truth)
	assert diff.mean() < 0.004, f'{label}: mean abs diff {diff.mean():.5f}'
	assert diff.max() < 0.03, f'{label}: max abs diff {diff.max():.4f}'
	opaque_cpu, opaque_gpu = (truth[..., 3] > 0.5).mean(), (out[..., 3] > 0.5).mean()
	assert opaque_cpu > 0.02
	assert abs(opaque_gpu - opaque_cpu) < 0.01, f'{label}: opaque share {opaque_gpu:.3f} vs {opaque_cpu:.3f}'
	# premultiplied ink: rgb never past alpha; no opaque black bite the CPU does not have
	# (mercury's cast shadow under the letters is black by design, so the two share it)
	assert (out[..., :3] <= out[..., 3:] + 1e-4).all()
	black_cpu = ((truth[..., 3] > 0.5) & (truth[..., :3].max(axis=-1) < 0.02)).mean()
	black_gpu = ((out[..., 3] > 0.5) & (out[..., :3].max(axis=-1) < 0.02)).mean()
	assert black_gpu <= black_cpu + 0.0005, f'{label}: opaque black {black_gpu:.4f} vs {black_cpu:.4f}'


@needsGpu
@pytest.mark.parametrize('name, look, gpu_module', PORTED_LOOKS, ids=[case[0] for case in PORTED_LOOKS])
def test_a_ported_look_on_the_gpu_is_deterministic_for_a_seed(name, look, gpu_module):
	mask = _mask()
	settings = {key: setting[0] for key, setting in look.SETTINGS.items()}
	first, second = _both(look, gpu_module, mask, settings)[1], _both(look, gpu_module, mask, settings)[1]
	assert np.array_equal(first, second)
	other = _both(look, gpu_module, mask, settings, seed=7)[1]
	assert not np.array_equal(first, other)


@needsGpu
@pytest.mark.parametrize('name, look, gpu_module', PORTED_LOOKS, ids=[case[0] for case in PORTED_LOOKS])
def test_a_ported_look_on_the_gpu_follows_the_light(name, look, gpu_module):
	mask = _mask()
	settings = {key: setting[0] for key, setting in look.SETTINGS.items()}
	day = _both(look, gpu_module, mask, settings, textlooks.Lit())[1]
	night = _both(look, gpu_module, mask, settings, textlooks.Lit((0.5, -0.62, 0.6), (0.78, 0.84, 1.0), (0.59, 0.73, 1.0), 0.0, 0.0))[1]
	opaque = day[..., 3] > 0.5
	assert opaque.any()
	assert np.abs(day[opaque][:, :3] - night[opaque][:, :3]).mean() > 0.02


@needsGpu
@pytest.mark.parametrize('name, look, gpu_module, changed', [
	('water', water, watergpu, {'tint': '#aa3311'}),
	('neon', neon, neongpu, {'glow': 1.0}),
	('mercury', mercury, mercurygpu, {'contrast': 0.0}),
], ids=['water', 'neon', 'mercury'])
def test_a_ported_looks_settings_are_read(name, look, gpu_module, changed):
	mask = _mask()
	settings = {key: setting[0] for key, setting in look.SETTINGS.items()}
	base, changed_out = _both(look, gpu_module, mask, settings)[1], _both(look, gpu_module, mask, {**settings, **changed})[1]
	assert not np.array_equal(base, changed_out)


@needsGpu
def test_a_cast_shadow_lays_behind_the_gpu_cloud():
	"""The cast is built from the rendered picture's alpha, so it works over the GPU picture too and stays in the box."""
	mask = _mask()
	settings = {**SETTINGS}
	out = _gpu(mask, settings)
	cast = textlooks.castShadow(out, 0.10, 0.14, (0.15, 0.23, 0.34), 0.55, 120.0)
	truth = textlooks.castShadow(_cpu(mask, settings), 0.10, 0.14, (0.15, 0.23, 0.34), 0.55, 120.0)
	assert cast.shape == truth.shape == out.shape == (*mask.shape, 4)
	assert cast.dtype == np.float32 and np.isfinite(cast).all()
	assert cast.min() >= -1e-4 and cast.max() <= 1.0 + 1e-4
	assert not np.array_equal(cast, out)
	assert cast[..., 3].sum() > out[..., 3].sum()
	# the same shadow as over the CPU picture: only the look's small float differences
	diff = np.abs(cast - truth)
	assert diff.mean() < 0.01, f'mean abs diff {diff.mean():.4f}'
	assert diff.max() < 0.45, f'max abs diff {diff.max():.3f}'
	# nothing reaches the picture's edge: the shadow sits inside the padded box
	for edge in (cast[0, :, 3], cast[-1, :, 3], cast[:, 0, 3], cast[:, -1, 3]):
		assert edge.max() < 0.02
