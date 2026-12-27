"""Run with `pytest` from the LevityDash checkout: `poetry run pytest /path/to/folder-watch/tests`."""
import importlib.util
import os
from pathlib import Path

os.environ.setdefault('LEVITYDASH_CONFIG_DEBUG', '1')  # a throwaway config; before LevityDash is imported
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

spec = importlib.util.spec_from_file_location('folder_watch', Path(__file__).parent.parent / 'folder_watch.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def plugin(folder):
	made = module.FolderWatch()
	made.setting = lambda name, default=None: str(folder)
	return made


def test_the_newest_file(tmp_path):
	for age, name in enumerate(('new.txt', 'old.txt')):
		(tmp_path / name).write_text('x')
		os.utime(tmp_path / name, (1000 - age, 1000 - age))
	assert plugin(tmp_path).fetch() == {'folder.files': 2, 'folder.newest': 1000, 'folder.newest.name': 'new.txt'}


def test_an_empty_folder_has_no_newest_file(tmp_path):
	assert plugin(tmp_path).fetch() == {'folder.files': 0, 'folder.newest': None, 'folder.newest.name': None}
