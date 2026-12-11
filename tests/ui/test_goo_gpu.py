"""The goo made on the GPU looks like the goo made on the CPU. Needs OpenGL 4.1 (skipped on the offscreen platform)."""
import numpy as np
import pytest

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
def test_gpu_goo_matches_the_cpu(dashboard, effects):
	from LevityDash.lib.ui.frontends.PySide import texteffect as te
	from LevityDash.lib.ui.frontends.PySide.Modules import Panel
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.DateTime import ClockComponent
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
	googpu.enable()
	try:
		if not googpu.available():
			pytest.skip('no OpenGL 4.1 context here')
		box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '80%', 'height': '60%'})
		text = ClockComponent(box, format='%-I:%M', **{'text-effect': effects}).textBox
		Text.updateTransform.__wrapped__(text, updatePath=True, reason='test')
		layer = next(l for l in text._effectLayers if l.effect is not None and l.effect.style == 'goo')
		path = layer.silhouette(text.path())
		ctx = layer._gooContext(path, path.boundingRect().height())
		blob, core = te._gooField(ctx.mask(path), layer.effect, ctx.px)(0.0)
		blob = layer._gooFinish(ctx, blob, core)
		cpu = _pixels(layer._gooPixmap(ctx, layer._gooArrays(ctx, blob, False)[0]))
		gpu = googpu.render(layer, ctx, path)
		assert gpu is not None
		diff = np.abs(cpu - _pixels(gpu))
		shadow = any(e['style'] == 'shadow' for e in effects)
		# the shadow is blurred at the picture's own size on the GPU: a few levels in its soft falloff
		assert diff.max() <= (8 if shadow else 2)
		assert diff.mean() < (0.3 if shadow else 0.02)
	finally:
		googpu.enable(False)
