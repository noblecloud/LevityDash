"""`builtin/JSON.py`: an address that answers in JSON becomes keys from the config alone. The server is on this machine."""
import asyncio
import json
import tomllib
from itertools import count

import pytest
from aiohttp import web

from LevityDash.lib.plugins import history
from LevityDash.lib.plugins.api import Missing, pick
from LevityDash.lib.plugins.builtin.JSON import JSON
from LevityDash.lib.plugins.categories import CategoryItem
from LevityDash.lib.utils.various import NoValue

_serial = count()

ANSWER = {
	'sensors': [{'name': 'cpu', 'value': 48.5}, {'name': 'disk', 'value': 31}],
	'load': {'1.min': 0.42}, 'ok': True, 'state': 'running', 'milliwatts': 420000, 'none': None,
	'jobs': [{'id': 7, 'meta': {'kind': 'nightly'}}, {'id': 9, 'meta': {'kind': 'weekly'}}],
}


@pytest.mark.parametrize('path, expected', [
	('state', 'running'), ('$.state', 'running'), ('sensors[0].value', 48.5), ('sensors.0.value', 48.5), ('sensors[-1].name', 'disk'),
	('sensors[name=disk].value', 31), ('load["1.min"]', 0.42), ("load['1.min']", 0.42), ('jobs[#]', 2), ('jobs[id=9].meta.kind', 'weekly'),
	('jobs[meta.kind="nightly"].id', 7), ('', ANSWER), ('none', None),
])
def test_a_path(path, expected):
	assert pick(ANSWER, path) == expected


@pytest.mark.parametrize('path', ['nope', 'sensors[5]', 'sensors[name=gpu].value', 'state.more', 'state[#]', 'none.x', 'ok[0]'])
def test_a_path_to_nothing(path):
	with pytest.raises(Missing):
		pick(ANSWER, path)


@pytest.mark.parametrize('path', ['a..b', 'a[', 'a]b', 'a[0]b', '.a', 'a.', 'a.[0]'])
def test_a_path_that_cannot_be_read(path):
	with pytest.raises(ValueError):
		pick(ANSWER, path)


@pytest.fixture
def run(tmp_path, monkeypatch):
	"""`run(toml, handler)`: the plugin on that config, each source asked once. Returns `(plugin, log lines, requests)`."""
	monkeypatch.setattr(history, 'recordRaw', lambda plugin, name, data: kept.append(name))
	kept = []

	def go(toml, answer=ANSWER, asks=1, status=200):
		plugin = type(f'JSON{next(_serial)}', (JSON,), {})()
		said, seen = [], []
		for level in ('warning', 'error', 'exception'):
			monkeypatch.setattr(plugin.pluginLog, level, lambda message, *a, **k: said.append(str(message)))

		async def handler(request):
			seen.append((request, await request.text()))
			return web.Response(text=answer if isinstance(answer, str) else json.dumps(answer), status=status)

		async def main():
			app = web.Application()
			app.router.add_route('*', '/{tail:.*}', handler)
			runner = web.AppRunner(app)
			await runner.setup()
			site = web.TCPSite(runner, '127.0.0.1', 0)
			await site.start()
			path = tmp_path / 'JSON.toml'
			path.write_text(toml.replace('SERVER', f'http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}'))
			tomllib.loads(path.read_text())
			plugin.config.path = path
			try:
				await plugin.onStart()
				for task in plugin._tasks:  # asked by hand below
					task.cancel()
				for source in plugin.sources:
					for _ in range(asks):
						await next(p for p in plugin.polls if p.name == source.name).once()
			finally:
				await plugin._tearDown()
				await runner.cleanup()
		asyncio.run(main())
		plugin.kept = kept
		return plugin, said, seen
	return go


def value(plugin, key):
	return plugin.realtime[CategoryItem(key)].value


def test_an_answer_becomes_keys(run):
	plugin, said, seen = run('''
[sources.nas]
url = "SERVER/status"
[sources.nas.keys]
"nas.cpu.temperature" = { path = "sensors[name=cpu].value", unit = "c", title = "Processor" }
"nas.power" = { path = "milliwatts", unit = "W", scale = 0.001 }
"nas.offset" = { path = "sensors[1].value", unit = "number", offset = -1 }
"nas.up" = { path = "ok", unit = "bool" }
"nas.state" = { path = "state", unit = "text" }
"nas.running" = { path = "state", unit = "bool", map = { running = true, stopped = false } }
"nas.jobs" = { path = "jobs[#]", unit = "number" }
"nas.nothing" = { path = "none", unit = "number" }
''')
	assert said == [] and plugin.kept == ['nas']
	assert plugin['nas.cpu.temperature'].title == 'Processor'
	assert [float(value(plugin, f'nas.{k}')) for k in ('power', 'offset', 'jobs')] == [420, 30, 2]
	assert str(value(plugin, 'nas.state')) == 'running' and value(plugin, 'nas.up') and value(plugin, 'nas.running')
	assert CategoryItem('nas.nothing') not in plugin.realtime or value(plugin, 'nas.nothing') is NoValue


def test_the_request_is_as_written(run, monkeypatch):
	monkeypatch.setenv('LEVITY_TEST_TOKEN', 'sesame')
	plugin, said, seen = run('''
[sources.jobs]
url = "SERVER/graphql"
bearer = "env:LEVITY_TEST_TOKEN"
headers = { X-Extra = "1" }
query = { limit = 5, all = true }
body = { query = "{ jobs }" }
history = false
keys = { "jobs.count" = { path = "jobs[#]", unit = "number" } }
[sources.login]
url = "SERVER/x"
username = "u"
password = "p"
method = "PUT"
keys = { "jobs.first" = { path = "jobs[0].id", unit = "number" } }
''')
	(first, body), (second, _) = seen
	assert (first.method, first.headers['Authorization'], first.headers['X-Extra']) == ('POST', 'Bearer sesame', '1')
	assert dict(first.query) == {'limit': '5', 'all': 'true'} and json.loads(body) == {'query': '{ jobs }'}
	assert second.method == 'PUT' and second.headers['Authorization'].startswith('Basic ')
	assert said == [] and plugin.kept == ['login']


def test_what_is_not_there_is_blank_and_said_once(run):
	plugin, said, _ = run('''
[sources.nas]
url = "SERVER/status"
[sources.nas.keys]
"blank.missing" = { path = "sensors[name=gpu].value", unit = "c" }
"blank.word" = { path = "state", unit = "c" }
"blank.scaled" = { path = "state", unit = "c", scale = 2 }
"blank.good" = { path = "sensors[0].value", unit = "c" }
''', asks=3)
	assert round(float(value(plugin, 'blank.good'))) in (48, 49, 119)
	for name in ('missing', 'word', 'scaled'):
		assert CategoryItem(f'blank.{name}') not in plugin.realtime or value(plugin, f'blank.{name}') is NoValue
	assert len(said) == 3 and any('gpu' in line and 'blank.missing' in line for line in said)


def test_text_is_read_with_a_pattern(run):
	plugin, said, _ = run('''
[sources.page]
url = "SERVER/"
answer = "text"
[sources.page.keys]
"page.queue" = { pattern = 'Queue:\\s*<b>(\\d+)</b>', unit = "number" }
"page.none" = { pattern = 'Nothing (\\d+)', unit = "number" }
''', answer='<p>Queue: <b>12</b></p>')
	assert float(value(plugin, 'page.queue')) == 12 and len(said) == 1


def test_what_is_written_wrong_is_named_and_the_rest_runs(run, monkeypatch):
	monkeypatch.delenv('LEVITY_NOT_SET', raising=False)
	plugin, said, seen = run('''
[sources.noUrl]
keys = { "bad.a" = { path = "ok", unit = "bool" } }
[sources.typo]
url = "SERVER/"
intervall = 5
[sources.empty]
url = "SERVER/"
[sources.off]
enabled = false
[sources.good]
url = "SERVER/"
bearer = "env:LEVITY_NOT_SET"
[sources.good.keys]
"rest.ok" = { path = "ok", unit = "bool" }
"rest.unit" = { path = "ok", unit = "Watts" }
"rest.nounit" = { path = "ok" }
"rest.path" = { path = "a[", unit = "W" }
"rest" = { path = "ok", unit = "W" }
"rest.room#attic" = { path = "sensors[0].value", unit = "c" }
"rest.room#cellar" = { path = "sensors[1].value", unit = "W" }
[sources.again]
url = "SERVER/"
keys = { "rest.ok" = { path = "ok", unit = "bool" } }
''')
	text = '\n'.join(said)
	assert value(plugin, 'rest.ok') and len(seen) == 1
	for part in ("'noUrl' is left out: it needs a url", "did you mean 'interval'?", 'it has no keys', "'Watts' is not a unit", 'rest.nounit needs a unit',
		"'a[' cannot be read", "'rest' is not a key name", 'rest.room#cellar must have the unit', 'comes from another source already', 'LEVITY_NOT_SET'):
		assert part in text, part
	assert 'Authorization' not in seen[0][0].headers


def test_a_failure_names_the_source_and_not_the_token(run):
	plugin, said, _ = run('''
[sources.nas]
url = "SERVER/status?key=sesame"
keys = { "fail.a" = { path = "ok", unit = "bool" } }
''', status=500, asks=3)
	assert len(said) == 1 and ': nas: ' in said[0] and '500' in said[0] and 'sesame' not in said[0]


def test_the_examples_in_the_docs_are_right(monkeypatch):
	import re
	from pathlib import Path
	from LevityDash.lib.plugins.builtin.JSON import Source
	text = (Path(__file__).parents[2] / 'docs/config/plugins/JSON.md').read_text()
	sources = {}
	for block in re.findall(r'```toml\n(.*?)```', text, re.S):
		sources |= tomllib.loads(block)['sources']
	assert set(sources) == {'cpython', 'freezer', 'printer'}
	for name, options in sources.items():
		source, wrong = Source.read(name, options)
		assert source.fields and wrong == []
