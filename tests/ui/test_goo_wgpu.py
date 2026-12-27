import os
os.environ['LEVITY_GOO_GPU_BACKEND']='wgpu'
import importlib.util
import numpy as np, pytest, time
from LevityDash.lib.ui.frontends.PySide import googpu

#: wgpu is optional (not a declared dependency). Without it there is nothing to compare with the CPU.
needsWgpu = pytest.mark.skipif(importlib.util.find_spec('wgpu') is None, reason='wgpu is not installed (pip install "wgpu==0.25.0")')

def _pixels(pixmap):
	image = pixmap.toImage()
	image = image.convertToFormat(image.Format.Format_RGBA8888_Premultiplied)
	return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width() * 4].astype(int)

@pytest.fixture(autouse=True)
def _gpu_off_afterwards():
	yield
	googpu.enable(False)


@needsWgpu
@pytest.mark.parametrize('effects', [
	[{'style': 'goo', 'spread': 0.03, 'round': 0.05}],
	[{'style': 'goo', 'spread': 0.012, 'gloss': 0.5}, {'style': 'bevel', 'depth': 0.04}],
	[{'style': 'goo', 'spread': 0.012}, {'style': 'bevel', 'depth': 0.04}, {'style': 'shadow', 'depth': 0.2, 'softness': 0.09}],
])
def test_wgpu(dashboard, effects):
	from LevityDash.lib.ui.frontends.PySide import texteffect as te
	from LevityDash.lib.ui.frontends.PySide.Modules import Panel
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.DateTime import ClockComponent
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
	googpu.enable()
	assert googpu.available()
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '80%', 'height': '60%'})
	text = ClockComponent(box, format='%-I:%M', **{'text-effect': effects}).textBox
	Text.updateTransform.__wrapped__(text, updatePath=True, reason='test')
	layer = next(l for l in text._effectLayers if l.effect is not None and l.effect.style == 'goo')
	path = layer.silhouette(text.path())
	ctx = layer._gooContext(path, path.boundingRect().height())
	blob, core = te._gooField(ctx.mask(path), layer.effect, ctx.px)(0.0)
	blob = layer._gooFinish(ctx, blob, core)
	# CPU: the whole job (mask, field, finish, lighting), not only the lighting
	t = time.perf_counter()
	cpu_blob, cpu_core = te._gooField(ctx.mask(path), layer.effect, ctx.px)(0.0)
	cpu_blob = layer._gooFinish(ctx, cpu_blob, cpu_core)
	cpu = _pixels(layer._gooPixmap(ctx, layer._gooArrays(ctx, cpu_blob, False)[0]))
	tc = time.perf_counter() - t
	import os
	def timed():
		e = googpu._engine
		if e is not None:
			e.stats = e.newStats()
		w0, c0 = time.perf_counter(), time.process_time()
		img = googpu.render(layer, ctx, path)
		w, c = time.perf_counter() - w0, time.process_time() - c0
		st = dict(googpu._engine.stats) if googpu._engine else {}
		return img, w, c, st
	gpu, cold, cold_cpu, cst = timed()
	warm = [timed() for _ in range(5)]
	gpu = warm[-1][0]
	best = min(warm, key=lambda r: r[1])
	st = best[3]
	print(f'\n{ctx.W}x{ctx.H} cpu {tc*1000:.0f}ms | gpu first {cold*1000:.0f}ms, warm ' + ' '.join(f'{r[1]*1000:.0f}' for r in warm)
	      + f' ms | best: {st.get("passes", 0)} passes, encode {st.get("encode", 0)*1000:.0f}ms, submit+wait+readback {st.get("wait", 0)*1000:.0f}ms,'
	      f' other {(best[1]-st.get("encode", 0)-st.get("wait", 0))*1000:.0f}ms, process cpu {best[2]*1000:.0f}ms | ' + ' '.join(f'{k}x{v}' for k, v in st.get('by', {}).items()))
	assert gpu is not None
	diff = np.abs(cpu - _pixels(gpu))
	assert googpu._engine.description
	shadow = any(e['style'] == 'shadow' for e in effects)
	assert diff.max() <= (8 if shadow else 2)
	assert diff.mean() < (0.3 if shadow else 0.02)


def _pixels_q(pixmap):
	return _pixels(pixmap)


@needsWgpu
def test_melt_frames_on_the_gpu_match_the_cpu(dashboard):
	"""A change animation's shapes (field + finish) and its lit frames come from the GPU and look like the CPU's."""
	from PySide6.QtGui import QTransform
	from LevityDash.lib.ui.frontends.PySide.Modules import Panel
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.DateTime import ClockComponent
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
	effects = [{'style': 'goo', 'spread': 0.012, 'gloss': 0.4}, {'style': 'bevel'}, {'style': 'shadow'}]
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '80%', 'height': '60%'})
	text = ClockComponent(box, format='%-I:%M', **{'text-effect': effects}).textBox
	Text.updateTransform.__wrapped__(text, updatePath=True, reason='test')
	layer = next(l for l in text._effectLayers if l.effect is not None and l.effect.style == 'goo')
	old = layer.silhouette(text.path())
	new = layer.silhouette(QTransform().translate(old.boundingRect().width() * 0.2, 0).map(text.path()))
	googpu.enable(False)
	cpu, _ = layer.gooTransition(old, new, 8, 0.09, 'goo')
	googpu.enable()
	assert googpu.available()
	gpu, ctx = layer.gooTransition(old, new, 8, 0.09, 'goo')
	calls = []
	real = googpu.lightImage
	googpu.lightImage = lambda *a: calls.append(1) or real(*a)
	blobs = []
	realBlob = googpu.blobArray
	googpu.blobArray = lambda *a: blobs.append(1) or realBlob(*a)
	try:
		pictures = {i: gpu(i) for i in (0, 3, 7)}
	finally:
		googpu.lightImage, googpu.blobArray = real, realBlob
	assert len(calls) == 3 and len(blobs) == 2, (calls, blobs)
	for i in (0, 3, 7):
		a, b = _pixels(cpu(i)), _pixels(pictures[i])
		diff = np.abs(a - b)
		print(f'\nframe {i}: diff max {diff.max()} mean {diff.mean():.4f}')
		assert diff.mean() < 0.5, f'frame {i}: mean {diff.mean():.3f}'


def test_without_wgpu_the_cpu_makes_the_goo(monkeypatch):
	"""A missing or broken wgpu never breaks the goo: nothing is made on the GPU and `render` answers None."""
	import sys
	from LevityDash.lib.ui.frontends.PySide import goowgpu
	monkeypatch.setenv('LEVITY_GOO_GPU_BACKEND', 'auto')
	monkeypatch.setattr(goowgpu, 'available', lambda: False)
	monkeypatch.setattr(sys, 'platform', 'darwin')
	monkeypatch.setattr(googpu, '_engine', None)
	googpu.enable()
	assert googpu.backend() == ''
	assert not googpu.available()
	monkeypatch.setattr(googpu, '_failed', False)
	monkeypatch.setattr(sys, 'platform', 'linux')
	monkeypatch.setattr(goowgpu, 'Engine', lambda: (_ for _ in ()).throw(RuntimeError('no adapter')))
	monkeypatch.setenv('LEVITY_GOO_GPU_BACKEND', 'wgpu')
	assert not googpu.available()
	assert googpu._failed
	googpu.enable(False)
