"""The default dashboard with two rooms indoors, a bedroom and a terrarium, each a Govee sensor named by identity."""
from default import *  # noqa: F403
import default

FREEZE = default.FREEZE
LEVITY = None  # beside this file, not over the shipped template
ROOMS = [('BEDROOM', '#bedroom', '$series-2'), ('TERRARIUM', '#terrarium', '$good')]

HEADER = default.HEADER.replace('The default dashboard for OpenMeteo, the forecast LevityDash starts with.',
                                'The default dashboard with a bedroom and a terrarium indoors (Govee sensors named bedroom and terrarium).')


def data():
	# Planes over the house, so the render shows the tracker: the radar scenario's aircraft, as the plugin publishes them.
	d = default.data(ROOMS, 'home')
	import yaml
	from pathlib import Path
	near = yaml.safe_load((Path(__file__).parent.parent / 'scenarios' / 'aircraft-near.yaml').read_text())['keys']
	d.keys.update({k: v for k, v in near.items() if k.startswith('aircraft.')})
	d.keys['aircraft.active'] = {'value': 1, 'unit': 'int', 'title': 'A plane is near'}
	return d


def radarCard():
	"""Rain on the map round the house, a card that joins the band only while the radar shows rain in its view.

	The map reads the place from `[Location]` in the config, like every other card, so nothing here names one.
	"""
	Y, H, CW = 68.5, 29.5, 18.24  # the band's cards, as `default.board` lays them out
	px, py = 1.2, 1.8
	x, iw = 2 + px, CW - 2 * px
	top = Y + py + CAP + 0.6  # noqa: F405
	radar = {'type': 'map', 'name': 'radar', 'layer': 'radar', 'scheme': 'darksky', 'zoom': 7, 'borders': 1.6, 'legend': False,
	         'place': False, 'radius': '4%', 'hide-when-clear': True, 'smooth': 'flow', 'geometry': g(x, top, iw, Y + H - py - top)}  # noqa: F405
	fill = {'color': {'color': '$surface', 'mix': {'with': '$info', 'by': 0.14}}, 'alpha': 0.62}
	card = nest('radarCard', (2, Y, CW, H), [cap_('RADAR', g(x, Y + py, iw, CAP), '$info'), radar], fill=fill)  # noqa: F405
	del card['geometry']  # the band places its cards
	return card


def board():
	doc = default.board(ROOMS)
	band = next(item for item in doc['items'][0]['items'] if item.get('name') == 'cards')
	slots = band['items']
	after = next((i + 1 for i, slot in enumerate(slots) if slot.get('name') == 'rainCard'), len(slots))
	slots.insert(after, radarCard())
	raise_(doc)
	return doc


def raise_(node, look='rim'):
	"""Every filled card gets `border.raised` (Neal's pick, 11-30), so the cards stand off the sky."""
	if isinstance(node, dict):
		border = node.get('border')
		if isinstance(border, dict) and border.get('enabled') and border.get('fill') and 'raised' not in border:
			border['raised'] = look
		for value in node.values():
			raise_(value, look)
	elif isinstance(node, list):
		for value in node:
			raise_(value, look)


if __name__ == '__main__':
	write('home', HEADER, board(), data(), FREEZE)  # noqa: F405
