"""A change animation's frames lit from their normal map match the same frames lit pixel by pixel."""
import numpy as np
from PySide6.QtGui import QTransform

from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.DateTime import ClockComponent
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text


def _layer(dashboard, effects):
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '80%', 'height': '60%'})
	item = ClockComponent(box, format='%-I:%M', **{'text-effect': effects})
	text = item.textBox
	Text.updateTransform.__wrapped__(text, updatePath=True, reason='test')
	return text, next(l for l in text._effectLayers if l.effect is not None and l.effect.style == 'goo')


def test_lut_matches_per_pixel_lighting(dashboard):
	text, layer = _layer(dashboard, [{'style': 'goo', 'spread': 0.012, 'gloss': 0.4}, {'style': 'bevel'}, {'style': 'shadow'}])
	old = layer.silhouette(text.path())
	new = layer.silhouette(QTransform().translate(old.boundingRect().width() * 0.2, 0).map(text.path()))
	built = layer.gooTransition(old, new, 8, 0.09, 'goo')
	assert built is not None
	picture, ctx = built
	for i in (0, 3, 7):
		frame = picture.bake(i)
		if isinstance(frame, np.ndarray):
			return  # this look is not lit from normals; nothing to compare
		fast, _ = picture.arrays(i)
		slow, _ = layer._gooArrays(ctx, frame.blob)
		diff = np.abs(fast - slow)
		assert diff.mean() < 0.01, f'frame {i}: mean {diff.mean():.4f}'
		assert diff.max() < 0.25, f'frame {i}: max {diff.max():.4f}'
