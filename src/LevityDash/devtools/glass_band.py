"""Turn the cards of a dashboard's bottom band (the group named `cards`) into liquid glass.

Usage: python glass_band.py DASHBOARD.levity [--dry-run]
Each card becomes hazy liquid glass tinted with its own fill colour (Neal 12-05).
Writes a backup beside the file first (DASHBOARD.levity.bak-glass-<time>). Only the `border` of each card in the band
changes: `fill` and `raised` go, `glass` comes in; radius, corners and everything else stay.
"""
import shutil, sys, time
from pathlib import Path
import yaml


def find(node, name):
	if isinstance(node, dict):
		if node.get('name') == name:
			return node
		for v in node.values():
			if (hit := find(v, name)) is not None:
				return hit
	elif isinstance(node, list):
		for v in node:
			if (hit := find(v, name)) is not None:
				return hit
	return None


def main():
	path = Path(sys.argv[1])
	doc = yaml.safe_load(path.read_text())
	band = find(doc, 'cards')
	if band is None:
		raise SystemExit('no item named "cards" in ' + str(path))
	changed = []
	cards = list(band.get('items', []))
	today = find(doc, 'todayCard')  # the overhead/sky card at the right end of the band
	if today is not None and today not in cards:
		cards.append(today)
	for card in cards:
		border = card.get('border') if isinstance(card, dict) else None
		if isinstance(border, dict) and border.get('enabled'):
			fill = border.pop('fill', None)
			border.pop('raised', None)
			# Hazy liquid glass stained with the card's own colour, as strongly as the fill was laid on.
			glass = {'style': 'liquid', 'haze': 1}
			if isinstance(fill, dict) and fill.get('color') is not None:
				glass['tint'] = fill['color']
				glass['tint-amount'] = round(float(fill.get('alpha', 0.6)) * 0.8, 2)
			elif isinstance(fill, str):
				glass['tint'] = fill
				glass['tint-amount'] = 0.5
			border['glass'] = glass
			border.setdefault('weight', 0)
			changed.append(card.get('name') or card.get('type'))
	print('glass on', len(changed), 'cards:', ', '.join(map(str, changed)))
	if '--dry-run' in sys.argv:
		return
	backup = path.with_name(path.name + time.strftime('.bak-glass-%Y%m%d-%H%M%S'))
	shutil.copy2(path, backup)
	path.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True))
	print('backup', backup)


if __name__ == '__main__':
	main()
