"""Dev: split the home board into layers for the frosted-slab look (phase 1 of 2).

Boots the board like render_dashboard.py, then writes into OUT_DIR:
  ground.png   what is behind the cards: the sky and stars, no items
  content.png  every item, on a transparent ground, with the glass cards' own faces left out
  layout.json  the glass cards' rectangles (px), the light (sun azimuth/altitude, screen lean, tint) and the size

`devtools/frosted_compose.py` (run with the Borosilicate venv) puts etched and slab glass between the two.

  poetry run python src/LevityDash/devtools/frosted_layers.py OUT_DIR --levity X.levity --seed src/LevityDash/devtools/design-seed \
      --scenario live-week --freeze-time 2026-12-22T13:00:00 --size 1920x1080
"""
import argparse
import json
import os
import sys
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _seed import seedEnvironment

seedEnvironment()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from LevityDash.devtools._boot import DEFAULT_SIZE, FROZEN_TIME, boot, shutdown


def main() -> int:
	p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	p.add_argument('out')
	p.add_argument('--levity')
	p.add_argument('--seed')
	p.add_argument('--scenario')
	p.add_argument('--size', default='x'.join(map(str, DEFAULT_SIZE)))
	p.add_argument('--settle', type=float, default=6.0)
	p.add_argument('--scale', type=float, default=1.0)
	p.add_argument('--freeze-time', metavar='ISO')
	args = p.parse_args()

	from datetime import datetime
	when = None
	if args.freeze_time:
		when = datetime.fromisoformat(args.freeze_time)
		when = when if when.tzinfo else when.astimezone()
	w, _, h = args.size.partition('x')
	app, dashboard = boot(seed=args.seed, levity=args.levity, size=(int(w), int(h)), settle=args.settle, plugins=False, freeze=when)
	try:
		from PySide6.QtCore import QRectF, Qt
		from PySide6.QtGui import QImage, QPainter
		from LevityDash.lib import light as lightlib
		from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Border
		from LevityDash.lib.ui.colors import theme

		scene = dashboard.scene
		rect = scene.sceneRect()
		scale = args.scale
		size = (rect.size() * scale).toSize()
		out = Path(args.out)
		out.mkdir(parents=True, exist_ok=True)

		# the ground, painted the way groundArray paints it (sky, stars, no items)
		ground = QImage(size, QImage.Format.Format_ARGB32)
		ground.fill(theme.color('background').QColor)
		painter = QPainter(ground)
		painter.scale(scale, scale)
		painter.translate(-rect.topLeft())
		scene._paintingGround = True
		try:
			scene.drawBackground(painter, rect)
		finally:
			scene._paintingGround = False
		painter.end()
		ground.save(str(out / 'ground.png'))

		# the glass cards, then hidden so the content layer has no face of theirs
		cards = []
		for item in scene.items():
			if isinstance(item, Border) and item.isVisible() and item._glassed():
				r = item.mapRectToScene(item.path().boundingRect())
				cards.append({'x': r.x() * scale, 'y': r.y() * scale, 'w': r.width() * scale, 'h': r.height() * scale,
				              'radius': item.radius_px(item.parent.rect()) * scale})
				item.setVisible(False)

		# content only: no ground. drawBackground returns at once while a Quick glass host is set and no ground capture runs
		held = scene.quickGlass
		scene.quickGlass = object()
		try:
			content = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
			content.fill(Qt.GlobalColor.transparent)
			painter = QPainter(content)
			painter.setRenderHint(QPainter.RenderHint.Antialiasing)
			painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
			scene.render(painter, QRectF(content.rect()), rect)
			painter.end()
		finally:
			scene.quickGlass = held
		content.save(str(out / 'content.png'))

		light = lightlib.current()
		dx, dy = lightlib.lean(light)
		(out / 'layout.json').write_text(json.dumps({
			'size': [size.width(), size.height()], 'scale': scale, 'cards': cards,
			'light': {'azimuth': light.azimuth, 'altitude': light.altitude, 'strength': light.strength, 'body': light.body,
			          'lean': [dx, dy], 'tint': list(lightlib.tint(light))},
		}, indent=1))
		print(f'wrote {out}: {len(cards)} glass cards, light {light.body} az {light.azimuth:.0f} alt {light.altitude:.0f}')
		return 0
	finally:
		shutdown(dashboard)


if __name__ == '__main__':
	raise SystemExit(main())
