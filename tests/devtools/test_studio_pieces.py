"""Free placement, times and the change report for pieces moved by hand. No dashboard is booted."""
import pytest

pytest.importorskip('PySide6')

import LevityDash  # noqa: F401
from LevityDash.devtools import _studio_pieces as pieces  # noqa: E402
from LevityDash.devtools import _studio_preset as m  # noqa: E402


def board():
	return m.Piece.fromDashboard('b', [{'type': 'group', 'name': 'clock', 'items': [
		{'type': 'stack', 'direction': 'horizontal', 'spacing': '7%', 'items': [
			{'format': '%-I:%M', 'name': 'time', 'flex': {'grow': 0}},
			{'type': 'stack', 'items': [{'type': 'moon', 'align-to': {'to': 'time'}}]},
		]},
	]}])


def test_flatten_places_the_leaves_in_the_outer_box():
	piece = board()
	rects = {(0, 0): (0, 0, 200, 100), (0, 0, 0): (50, 0, 100, 100), (0, 0, 1, 0): (160, 10, 40, 30)}
	moved = pieces.flatten(piece, (0, 0), rects)
	assert moved == {(0, 0, 0): (0, 0, 0), (0, 0, 1, 0): (0, 0, 1)}
	group = piece.node((0, 0))
	assert group['type'] == 'group' and 'spacing' not in group and 'direction' not in group
	assert group['items'][1] == {'type': 'moon', 'geometry': {'x': '80.0%', 'y': '10.0%', 'width': '20.0%', 'height': '30.0%'}}


@pytest.mark.parametrize('text, hm', [('2:47 pm', (14, 47)), ('12:58 pm', (12, 58)), ('10:00 am', (10, 0)), ('12:05 am', (0, 5)), ('23:10', (23, 10))])
def test_parse_time(text, hm):
	when = pieces.parseTime(text)
	assert (when.hour, when.minute) == hm
	assert when.date().isoformat() == '2026-12-24'


def test_only_changes_are_reported():
	old, new = board(), board()
	assert pieces.changes(old, new, {}, {}) == 'Nothing changed.'
	new.node((0, 0, 0))['tracking'] = 0.1
	text = pieces.changes(old, new, {}, {})
	assert 'tracking: (unset) -> 0.1' in text and 'moon' not in text
