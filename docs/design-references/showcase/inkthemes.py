"""The colour ways of the `ink` theme, one row each, written to `src/LevityDash/resources/themes/ink-*.yaml`.

A colour way is a ground, two tiles and one accent, by day and after dark. By day the tiles are the ink and the paper of
that colour way. After dark both tiles are deep tones and the writing is light on both, so nothing on the wall glares.
`ink-<name>` is the day side; a dashboard with `night: true` turns to `ink-<name>-night` by itself. The accent can differ
on the two tiles (yellow shows on navy and not on paper). `ink` (Grey) and `ink-night`, its dark half, are written by hand.

The words on the ground are worked out here: whichever of the two tile colours reads on it, softened as far as 4.6:1.
"""
from kit import ROOT

THEMES = ROOT / 'src/LevityDash/resources/themes'

# name: (title, what it looks like,
#        day   (ground, dark tile, light tile, accent on dark, accent on light),
#        night (ground, dark tile, second tile, writing, accent))
# A ground of several colours is a gradient, top left to bottom right.
WAYS = {
	'sand': ('Sand', 'warm sand and burnt orange',
	         ('#d9d0bf', '#111110', '#f4f2ed', '#e0542b', '#d64a22'), ('#2b2620', '#12100d', '#453d32', '#f3ecdf', '#f0683c')),
	'slate': ('Slate', 'cool grey and cobalt',
	          ('#a4a9b3', '#111110', '#f4f2ed', '#5f82ff', '#2f5bff'), ('#20242c', '#0d0f13', '#363d4a', '#eceff5', '#7b98ff')),
	'moss': ('Moss', 'olive and leaf green',
	         ('#a2a58f', '#111110', '#f4f2ed', '#3fbf6d', '#1f9d4c'), ('#212418', '#0e100a', '#383d2a', '#eef0e2', '#5fd488')),
	'signal': ('Signal', 'the red-orange as the ground',
	           ('#ff4a1c', '#14100e', '#fff6ee', '#ff5a2c', '#ee3a0c'), ('#3b1006', '#140604', '#672010', '#ffeee4', '#ff6a3c')),
	'butter': ('Butter', 'egg yellow with a tomato mark',
	           ('#f3c63f', '#1d1707', '#fffaea', '#ff5b35', '#e2401a'), ('#2e2408', '#130f04', '#4d3d10', '#fff3cf', '#ffc52e')),
	'cobalt': ('Cobalt', 'bright blue with yellow on navy and blue on paper',
	           ('#2b52ee', '#0a1236', '#f2f5ff', '#ffd024', '#2b52ee'), ('#101c5c', '#070c26', '#20338f', '#eaf0ff', '#ffd024')),
	'pine': ('Pine', 'bottle green, cream and amber',
	         ('#1d5b45', '#08211a', '#f4f1e1', '#f6b62c', '#d2571a'), ('#0f3528', '#051611', '#1b503d', '#f1efdd', '#f6b62c')),
	'lagoon': ('Lagoon', 'sea green with a coral mark',
	           ('#55bdb2', '#07292e', '#eefaf6', '#ff7d5a', '#e2512c'), ('#0b3a3e', '#04181b', '#124e52', '#e4f7f3', '#ff7d5a')),
	'rose': ('Rose', 'pink, oxblood and a hot pink mark',
	         ('#f3a9b8', '#3a0a1d', '#fff4f3', '#ff6d92', '#e3184d'), ('#41101f', '#1a050d', '#6a1c35', '#ffe9ec', '#ff7899')),
	'lilac': ('Lilac', 'lilac, aubergine and a peach mark',
	          ('#baa8ee', '#22133f', '#f9f5ff', '#ff9a6b', '#6c36e2'), ('#271650', '#0f0822', '#422a7c', '#f0e9ff', '#ff9a6b')),
	'dawn': ('Dawn', 'a sky from peach to violet, ember after dark',
	         (('#ffc08a', '#f59aa0', '#a995dc'), '#25193a', '#fff7f0', '#ff8a5c', '#e2502a'),
	         (('#1a1440', '#4a1f52', '#8c3b3c'), '#120c22', '#5c3b7a', '#ffeee6', '#ff8a5c')),
	'polar': ('Polar', 'ice blue to white, aurora after dark',
	          (('#eaf3f7', '#c3dcea', '#93bbd6'), '#0c2233', '#fbfdfe', '#4fd6c4', '#0f8f9c'),
	          (('#07172a', '#0c3d4a', '#1f7a62'), '#06101c', '#123647', '#e6f6f7', '#5cf0c4')),
}


def _rgb(c):
	return tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))


def _hex(rgb):
	return '#' + ''.join(f'{round(v):02x}' for v in rgb)


def mix(a, b, t):
	return _hex(x + (y - x) * t for x, y in zip(_rgb(a), _rgb(b)))


def _luminance(c):
	r, g, b = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in (x / 255 for x in _rgb(c)))
	return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
	hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
	return (hi + 0.05) / (lo + 0.05)


def soften(ink, ground, most, least=4.6):
	"""`ink` moved toward the ground by up to `most`, as long as it still reads at `least` to 1."""
	t = most
	while t > 0 and contrast(mix(ink, ground, t), ground) < least:
		t -= 0.02
	return mix(ink, ground, max(t, 0))


def _file(name, title, look, ground, dark, light, onDark, onLight, accentDark, accentLight, night, half):
	stops = ground if isinstance(ground, tuple) else None
	flat = stops[len(stops) // 2] if stops else ground
	best = max(('#ffffff' if night else light, dark), key=lambda c: contrast(c, flat)) if not night else onDark
	if contrast(best, flat) < 4.6:
		best = max('#000000', '#ffffff', key=lambda c: contrast(c, flat))
	mode = 'dark' if night or best == light else 'light'
	colors = {
		'background': flat, 'surface': light, 'sunk': mix(light, dark, 0.06), 'text': best, 'muted': soften(best, flat, 0.2), 'faint': soften(best, flat, 0.3),
		'rule': mix(light, onLight, 0.14), 'accent': accentDark if night or mode == 'dark' else accentLight, 'accent-text': soften(accentLight, light, 0),
		'on-accent': dark, 'good': onLight, 'warn': accentLight, 'bad': accentLight, 'info': onLight, 'series-1': accentLight, 'icon': mix(onLight, light, 0.4),
		'tile-dark': dark, 'tile-light': light, 'ink-dark': onDark, 'ink-light': onLight,
	}
	lines = [f'# Ink, {title}: {look}. {"After dark." if night else "The day side; a dashboard with `night: true` turns to the other half after dark."}',
	         '# Written by docs/design-references/showcase/inkthemes.py; edit that and run build.py.',
	         f'name: {name}', f'variant: {{of: ink, title: {title}}}', f'mode: {"dark" if night else "light"}', 'extends: ink', '', 'colors:']
	lines += [f"  {k}: '{v}'" for k, v in colors.items()]
	lines += [f"  accent-dark: '{accentDark}'", f"  accent-light: '{accentLight}'",
	          f"  cap-dark: {{color: '{onDark}', alpha: 0.62}}", f"  cap-light: {{color: '{onLight}', alpha: 0.62}}",
	          f"  rule-dark: {{color: '{onDark}', alpha: 0.2}}", f"  rule-light: {{color: '{onLight}', alpha: 0.18}}",
	          f"  moon: '{onDark}'", f"  moon-shade: '{mix(dark, onDark, 0.2)}'"]
	if stops:
		at = ', '.join(f"{i}: '{c}'" for i, c in enumerate(stops))
		lines += ['', 'scales:', f'  backdrop: {{{at}}}']
	lines += ['', 'night:', f'  theme: {half}', '  dim: 0', '']
	(THEMES / f'{name}.yaml').write_text('\n'.join(lines))
	return name


def build():
	out = []
	for key, (title, look, day, night) in WAYS.items():
		ground, dark, light, a, b = day
		out.append(_file(f'ink-{key}', title, look, ground, dark, light, light, dark, a, b, False, f'ink-{key}-night'))
		ground, dark, second, ink, accent = night
		out.append(_file(f'ink-{key}-night', title, look, ground, dark, second, ink, ink, accent, accent, True, f'ink-{key}-night'))
	return out
