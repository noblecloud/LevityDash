"""An edit that removes items must remove them from the board, not leave the old ones behind."""
import pytest

from LevityDash.lib.EasyPath import EasyPathFile

G = '{x: 0%, y: 0%, width: 100%, height: 100%}'


def _dash(body: str) -> str:
	return 'items:\n' + body


def _board_names(base):
	from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
	return sorted(
		(type(i).__name__, getattr(i, '_stateName', None) or '')
		for i in base.scene().items()
		if isinstance(i, Panel) and i is not base and i.scene() is not None
	)


@pytest.fixture
def board(dashboard):
	from LevityDash.lib.config import userConfig
	base = dashboard.scene.base
	saves = userConfig.userPath['saves']['dashboards'].path
	saves.mkdir(parents=True, exist_ok=True)
	path = saves / 'test-leftovers.levity'
	was = base.filePath

	def show(text):
		path.write_text(text)
		if base.filePath is None or base._path(base.filePath) != path.absolute():
			base.filePath = EasyPathFile(path)
			base._load(base.filePath)
		else:
			base.liveReload()
		dashboard.wait_until(lambda: True)
		for _ in range(8):
			dashboard.app.processEvents()
		return _board_names(base)

	yield show
	path.unlink(missing_ok=True)
	base._checkpoints().forget(path)
	if was is not None:
		base.filePath = was
		base._load(was)


def test_children_removed_from_a_group(board):
	two = _dash(f'  - type: group\n    name: box\n    geometry: {G}\n    items:\n      - {{type: group, name: a, geometry: {G}}}\n      - {{type: group, name: b, geometry: {G}}}\n')
	one = two.replace('      - {type: group, name: b, geometry: ' + G + '}\n', '')
	none = _dash(f'  - type: group\n    name: box\n    geometry: {G}\n')
	assert ('Panel', 'b') in board(two)
	assert ('Panel', 'b') not in board(one)
	after = board(none)
	assert ('Panel', 'a') not in after and ('Panel', 'box') in after


def test_a_group_replaced_by_another_container(board):
	before = _dash(f'  - type: group\n    name: box\n    geometry: {G}\n    items:\n      - {{type: group, name: a, geometry: {G}}}\n')
	after = _dash(f'  - type: group\n    name: other\n    geometry: {G}\n')
	board(before)
	names = board(after)
	assert ('Panel', 'a') not in names and ('Panel', 'box') not in names


def test_clock_components_removed(board):
	three = _dash(f'  - type: clock\n    name: c\n    geometry: {G}\n    items:\n      - {{format: "%H", geometry: {G}}}\n      - {{format: "%M", geometry: {G}}}\n      - {{format: "%S", geometry: {G}}}\n')
	one = three.replace('      - {format: "%M", geometry: ' + G + '}\n', '').replace('      - {format: "%S", geometry: ' + G + '}\n', '')
	assert len([n for n in board(three) if n[0] == 'ClockComponent']) == 3
	assert len([n for n in board(one) if n[0] == 'ClockComponent']) == 1
