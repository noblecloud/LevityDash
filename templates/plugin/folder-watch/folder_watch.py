"""How many files are in a folder, and when the newest one came. A small plugin to copy and change."""
from pathlib import Path

from LevityDash.lib.plugins.api import Key, PollingPlugin


class FolderWatch(PollingPlugin):
	# Every key it publishes, with its unit and the name a board shows.
	keys = {
		'folder.files': Key('number', 'Files'),
		'folder.newest': Key('time', 'Newest file'),
		'folder.newest.name': Key('text', 'Newest file name'),
	}
	# The settings and their defaults. They make the config.toml beside this file.
	settings = {'folder': '~/Downloads', 'interval': 10}

	def fetch(self):
		"""Called every `interval` seconds. A plain `def` runs on a thread of its own, so it may wait for a disk; write
		`async def` to use `await self.http.json(...)`."""
		folder = Path(self.setting('folder')).expanduser()
		files = [f for f in folder.iterdir() if f.is_file()]  # an error here is logged once and tried again later
		newest = max(files, key=lambda f: f.stat().st_mtime, default=None)
		return {
			'folder.files': len(files),
			# None says there is no reading. Never publish 0 or a word in its place.
			'folder.newest': newest.stat().st_mtime if newest else None,
			'folder.newest.name': newest.name if newest else None,
		}


__plugin__ = FolderWatch
