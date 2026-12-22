import os
os.environ['LEVITY_GOO_GPU_BACKEND']='wgpu'
import numpy as np, pytest, time
from LevityDash.lib.ui.frontends.PySide import googpu

def _pixels(pixmap):
	image = pixmap.toImage()
	image = image.convertToFormat(image.Format.Format_RGBA8888_Premultiplied)
	return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width() * 4].astype(int)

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
	t=time.perf_counter()
	cpu = _pixels(layer._gooPixmap(ctx, layer._gooArrays(ctx, blob, False)[0]))
	tc=time.perf_counter()-t
	googpu.render(layer, ctx, path)
	t=time.perf_counter()
	gpu = googpu.render(layer, ctx, path)
	tg=time.perf_counter()-t
	assert gpu is not None
	diff = np.abs(cpu - _pixels(gpu))
	print(f'\n{ctx.W}x{ctx.H} cpu {tc*1000:.0f}ms gpu {tg*1000:.0f}ms diff max {diff.max()} mean {diff.mean():.4f}', googpu._engine.description)
	shadow = any(e['style'] == 'shadow' for e in effects)
	assert diff.max() <= (8 if shadow else 2)
	assert diff.mean() < (0.3 if shadow else 0.02)
