"""Added light for a painter that has no Plus blend."""
from PySide6.QtGui import QImage

__all__ = ['emissive']


def emissive(image: QImage) -> QImage:
	"""Starlight is added to the sky (`LevityScene._drawStars` paints with Plus); Canvas Painter only has SourceOver.
	Give each pixel an alpha equal to its brightest channel, so SourceOver adds nearly the same light rather than
	painting the faded stars as dark dots."""
	try:
		import numpy as np
	except ImportError:
		return image
	image = image.convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
	view = np.frombuffer(image.bits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)
	rgb = view[:, :image.width(), :3]
	view[:, :image.width(), 3] = rgb.max(axis=2)
	return image
