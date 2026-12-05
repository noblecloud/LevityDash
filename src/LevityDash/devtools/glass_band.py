"""Turn the cards of a dashboard's bottom band (the group named `cards`) into liquid glass.

Usage: python glass_band.py DASHBOARD.levity [--clear] [--dry-run]
Default is liquid glass darkened a little (so light text stays readable over a bright overcast sky); --clear is the
plain liquid default.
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
	style = 'liquid' if '--clear' in sys.argv else {'style': 'liquid', 'tint': '#161a24', 'tint-amount': 0.45, 'blur': 0.012, 'haze': 0.3}
	doc = yaml.safe_load(path.read_text())
	band = find(doc, 'cards')
	if band is None:
		raise SystemExit('no item named "cards" in ' + str(path))
	changed = []
	for card in band.get('items', []):
		border = card.get('border') if isinstance(card, dict) else None
		if isinstance(border, dict) and border.get('enabled'):
			border.pop('fill', None)
			border.pop('raised', None)
			border['glass'] = style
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
