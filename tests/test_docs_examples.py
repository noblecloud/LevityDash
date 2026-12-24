"""The example dashboards in the docs: they load, read only keys that a plugin really publishes, and have their pictures."""
import re
from pathlib import Path

import pytest
import yaml

from LevityDash.lib import presets
from LevityDash.lib.plugins.builtin import Astronomy, Host, OpenMeteo

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / 'docs'
EXAMPLES = sorted((DOCS / 'examples').rglob('*.levity'))
KEY = re.compile(r'\b(?:environment|astronomy|system|indoor)\.[A-Za-z0-9_.]*[A-Za-z0-9_]')
PICTURE = re.compile(r'_images/(?:docs|examples)/[\w.-]+')


def _published():  # the battery is a Govee sensor's
	return {'indoor.battery.battery', *Astronomy.ASTRONOMY_KEYS, *Host.HOST_KEYS, *map(str, OpenMeteo.schema)}


def _texts(node):
	if isinstance(node, dict):
		for key, value in node.items():
			yield str(key)
			yield from _texts(value)
	elif isinstance(node, list):
		for value in node:
			yield from _texts(value)
	elif isinstance(node, str):
		yield node


def _failed(node):
	if isinstance(node, dict):
		yield from ([node] if node.get('type') == presets.FAILED else [])
		for value in node.values():
			yield from _failed(value)
	elif isinstance(node, list):
		for value in node:
			yield from _failed(value)


@pytest.mark.parametrize('path', EXAMPLES, ids=lambda p: p.stem)
def test_an_example_loads_and_reads_only_published_keys(path):
	data = presets.expand(yaml.safe_load(path.read_text()))
	assert not list(_failed(data)), [f['message'] for f in _failed(data)]
	used = {key for text in _texts(data) for key in KEY.findall(text)}
	assert used <= _published(), f'nothing publishes {sorted(used - _published())}'


def test_every_picture_the_docs_show_exists():
	pages = [*DOCS.glob('*.md'), *DOCS.glob('about/*.md'), *DOCS.glob('config/**/*.md'), DOCS / 'coverpage.html', ROOT / 'README.md']
	missing = {(page.name, name) for page in pages for name in PICTURE.findall(page.read_text()) if not (DOCS / name).is_file()}
	assert not missing
