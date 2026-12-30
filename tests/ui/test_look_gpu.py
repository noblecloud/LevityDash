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


# -- the cloud look's joined weather icon (`lookpicture.py`): part colours on both paths --


ICON_KINDS = ['clear', 'partly', 'rain', 'snow', 'storm', 'clear-night', 'fog', 'cloud', 'partly-night']


def _icon_job(kind, px=110.0):
	"""A text outline with a joined `kind` icon in text coordinates, as `lookpicture._job` hands the worker."""
	from types import SimpleNamespace
	from PySide6.QtCore import QRectF
	from PySide6.QtGui import QColor, QPainterPath
	from LevityDash.lib.ui.frontends.PySide import gooicon, lookpicture
	text = QPainterPath()
	text.addRoundedRect(QRectF(0, 0, 0.6 * px, 0.85 * px), 0.18 * px, 0.18 * px)
	made = gooicon.join(kind, QPainterPath(text), 0.64, 0.075, 0.1, None, fuse=0.06)   # LOOK_ICON_FUSE
	pad = 0.2 * px
	box = made.path.boundingRect().adjusted(-pad, -pad, pad, pad)
	w, h = max(2, int(box.width())), max(2, int(box.height()))
	box = QRectF(box.left(), box.top(), w, h)
	ink = QColor('#f5ead8')
	return SimpleNamespace(look=cloud, name='cloud', settings={}, path=made.path, plain=text, box=box, scale=1.0, w=w, h=h, px=px,
	                       ink=ink.getRgbF(), light=(321.0, 37.0, (1.0, 0.95, 0.86), (0.59, 0.73, 1.0), 1.0, 0.0),
	                       parts=[(QPainterPath(p), c) for p, c in made.parts], kind=kind)


def _part_centres(job):
	"""A pixel deep inside each part where no later (front) part covers it."""
	from scipy import ndimage as nd
	from LevityDash.lib.ui.frontends.PySide import lookpicture
	masks = [lookpicture._raster(path, job) for path, _ in job.parts]
	out = []
	for i, mask in enumerate(masks):
		exposed = mask > 0.9
		for ahead in masks[i + 1:]:
			exposed &= ahead < 0.1
		deep = nd.distance_transform_edt(exposed)
		assert deep.max() > 0.5, f'no uncovered pixel in part {i}'
		out.append(np.unravel_index(np.argmax(deep), deep.shape))
	return out


@pytest.mark.parametrize('kind', ICON_KINDS)
def test_cloud_look_icon_parts_take_their_own_colours(kind, monkeypatch):
	"""With the renderer's own shading, every icon part's pixels get exactly that part's colour and the digits stay ink."""
	from PySide6.QtGui import QColor
	from LevityDash.lib.ui.frontends.PySide import lookpicture
	monkeypatch.setattr(lookpicture, 'ICON_BLEND', 0.0001)   # no neighbour bleed: each part's own fill colour
	job = _icon_job(kind)
	out = np.zeros((job.h, job.w, 4), np.float32)
	out[..., :3] = lookpicture._srgb(lookpicture._linear(np.asarray(job.ink[:3], np.float32)))
	out[..., 3] = 1.0
	tinted = lookpicture._tint(out, job)
	assert np.allclose(tinted[..., 3], 1.0)
	for (_, colour), (y, x) in zip(job.parts, _part_centres(job)):
		want = np.asarray(QColor(colour).getRgbF()[:3], np.float32)
		assert np.abs(tinted[y, x, :3] - want).max() < 0.03, f'{kind} {colour}: {tinted[y, x, :3]} vs {want}'
	# a digit's centre far from the icon is untouched
	from scipy import ndimage as nd
	from LevityDash.lib.ui.frontends.PySide import lookpicture as lp
	dist = nd.distance_transform_edt(~np.stack([lp._raster(p, job) > 0.5 for p, _ in job.parts]).any(axis=0))
	inside = lp._raster(job.plain, job) > 0.9
	y, x = np.unravel_index(np.argmax(np.where(inside, dist, 0)), dist.shape)
	assert dist[y, x] > 0.2 * job.px
	assert np.allclose(tinted[y, x], out[y, x], atol=2 / 255)


def test_cloud_look_icon_is_coloured_on_the_cpu():
	from LevityDash.lib.ui.frontends.PySide import lookpicture
	job = _icon_job('rain')
	canvas = textlooks.Canvas(lookpicture._raster(job.path, job), float(job.px), tuple(job.ink[:3]), lookpicture._lit(job.light), 1)
	settings = {name: setting[0] for name, setting in cloud.SETTINGS.items()}
	raw = cloud.render(canvas, **settings)
	tinted = lookpicture._tint(raw.copy(), job)
	assert tinted.shape == raw.shape and np.allclose(tinted[..., 3], raw[..., 3])
	assert (tinted[..., :3] <= tinted[..., 3:] + 1e-4).all() and np.isfinite(tinted).all()
	# each part's pixels changed away from the cream cloud (the rain is bluer; the cloud is cooler than the ink)
	for (path, colour), (y, x) in zip(job.parts, _part_centres(job)):
		assert np.abs(tinted[y, x, :3] - raw[y, x, :3]).max() > 0.02, f'{colour} was not coloured'


@needsGpu
def test_cloud_look_icon_is_coloured_on_the_gpu_and_matches_the_cpu():
	from LevityDash.lib.ui.frontends.PySide import lookpicture
	job = _icon_job('rain')
	canvas = textlooks.Canvas(lookpicture._raster(job.path, job), float(job.px), tuple(job.ink[:3]), lookpicture._lit(job.light), 1)
	settings = {name: setting[0] for name, setting in cloud.SETTINGS.items()}
	raw_cpu, raw_gpu = cloud.render(canvas, **settings), cloudgpu.render_gpu(canvas, **settings)
	cpu, gpu = lookpicture._tint(raw_cpu.copy(), job), lookpicture._tint(raw_gpu.copy(), job)
	diff = np.abs(cpu - gpu)
	assert diff.mean() < 0.01 and diff.max() < 0.45, f'mean {diff.mean():.4f} max {diff.max():.3f}'
	for (path, colour), (y, x) in zip(job.parts, _part_centres(job)):
		assert np.abs(gpu[y, x, :3] - raw_gpu[y, x, :3]).max() > 0.02, f'{colour} was not coloured on the GPU'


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
