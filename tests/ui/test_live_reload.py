"""A dashboard file edited while the app runs: applied when it holds up, refused or rolled back when it does not."""
import pytest

from LevityDash.lib.EasyPath import EasyPathFile

GOOD = 'items:\n  - type: group\n    name: only\n    geometry: {x: 0%, y: 0%, width: 100%, height: 100%}\n'
MOVED = GOOD.replace('width: 100%', 'width: 60%')
NOT_YAML = 'items:\n  - type: group\n   name: [oops\n'
BROKEN_ITEM = GOOD + '  - type: realtime.gauge\n    key: 12\n    geometry: 7\n'


def _settle(dashboard):
	for _ in range(5):
		dashboard.app.processEvents()


@pytest.fixture
def board(dashboard):
	from LevityDash.lib.config import userConfig
	base = dashboard.scene.base
	saves = userConfig.userPath['saves']['dashboards'].path
	saves.mkdir(parents=True, exist_ok=True)
	path = saves / 'test-live-reload.levity'
	path.write_text(GOOD)
	was = base.filePath
	base.filePath = EasyPathFile(path)
	base._load(base.filePath)
	_settle(dashboard)
	yield base, path, dashboard
	path.unlink(missing_ok=True)
	base._checkpoints().forget(path)
	if was is not None:
		base.filePath = was
		base._load(was)
		_settle(dashboard)


def _names(base):
	return sorted(getattr(i, '_stateName', None) or '' for i in base.childPanels)


def test_an_unchanged_file_does_nothing(board):
	base, path, d = board
	assert base.liveReload() is None


def test_an_edit_is_applied_and_reported_by_name(board):
	base, path, d = board
	panel = base.childPanels[0]
	path.write_text(MOVED)
	change = base.liveReload()
	_settle(d)
	assert change is not None and change.changed == ['only']
	# the same live item, edited in place: matched by its name, not rebuilt
	assert base.childPanels[0] is panel


def test_a_file_that_does_not_parse_leaves_the_board_alone(board):
	base, path, d = board
	panel = base.childPanels[0]
	path.write_text(NOT_YAML)
	assert base.liveReload() is None
	assert base.childPanels == [panel]
	# said once per save: a second check of the same text stays quiet and still changes nothing
	assert base.liveReload() is None
	# and the next good save works
	path.write_text(MOVED)
	assert base.liveReload() is not None


def test_a_file_that_builds_badly_is_rolled_back(board):
	base, path, d = board
	path.write_text(BROKEN_ITEM)
	assert base.liveReload() is None
	d.wait_until(lambda: base._errorTiles() == 0, message='the bad build left an error tile on the board')
	assert _names(base) == ['only']
	assert base._loadedText == BROKEN_ITEM  # known bad, not retried until it changes


def test_start_up_with_a_bad_file_shows_the_last_good_one(board):
	base, path, d = board
	assert base._checkpoints().load(path).text == GOOD
	base.clear()
	path.write_text(NOT_YAML)
	base._load(path, interactive=False)
	_settle(d)
	assert _names(base) == ['only'] and base._loadedFromCheckpoint
