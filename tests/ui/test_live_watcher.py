"""The watcher: a saved file is picked up on its own, a bad config.toml is refused, a restart-only section is only reported."""
import pytest

from LevityDash.lib.EasyPath import EasyPathFile
from LevityDash.lib.config import userConfig
from LevityDash.lib.ui.frontends.PySide.Modules import LiveReload

GOOD = 'items:\n  - type: group\n    name: only\n    geometry: {x: 0%, y: 0%, width: 100%, height: 100%}\n'


@pytest.fixture
def watched(dashboard):
	base = dashboard.scene.base
	saves = userConfig.userPath['saves']['dashboards'].path
	saves.mkdir(parents=True, exist_ok=True)
	path = saves / 'test-live-watch.levity'
	path.write_text(GOOD)
	was = base.filePath
	base.filePath = EasyPathFile(path)
	base._load(base.filePath)
	live = LiveReload.LiveReload(base)
	yield base, path, live, dashboard
	live.deleteLater()
	path.unlink(missing_ok=True)
	base._checkpoints().forget(path)
	if was is not None:
		base.filePath = was
		base._load(was)


def test_a_save_is_picked_up_by_the_watcher(watched):
	base, path, live, d = watched
	path.write_text(GOOD.replace('100%', '70%'))
	d.wait_until(lambda: '70%' in (base._loadedText or ''), timeout=5, message='the saved file was never applied')


def test_a_bad_config_is_refused_and_a_good_one_read(watched, tmp_path):
	base, path, live, d = watched
	cfg = live._config
	original = cfg.read_text()
	try:
		cfg.write_text(original + '\n[Display\nbroken = \n')
		assert live._reloadConfig() is None
		cfg.write_text(original + '\n[LiveWatchTest]\nvalue = "1"\n')
		assert live._reloadConfig() == {'LiveWatchTest': {'value'}}
		assert userConfig.get('LiveWatchTest', 'value') == '1'
		assert live._reloadConfig() is None  # nothing new
		cfg.write_text(original + '\n[Backend]\nrestart-only-test = "1"\n')
		assert live._reloadConfig() is None  # reported, nothing rebuilt
	finally:
		cfg.write_text(original)
		live._reloadConfig()
