"""The code in `docs/plugins/authoring.md` works as it is printed."""
import asyncio
import re
import tomllib
from pathlib import Path

from LevityDash.lib.addons import parseManifest
from LevityDash.lib.plugins.categories import CategoryItem

TEXT = (Path(__file__).parents[2] / 'docs/plugins/authoring.md').read_text()


def blocks(language):
	return re.findall(rf'```{language}\n(.*?)```', TEXT, re.S)


def example(name):
	code = next(b for b in blocks('python') if f'class {name}(' in b)
	space = {}
	exec(code, space)  # noqa: S102 - our own document
	return space['__plugin__']


def test_the_manifest():
	manifest = parseManifest(next(b for b in blocks('toml') if 'entry =' in b))
	assert manifest.id == 'power-meter' and manifest.keys == ('power.*',)
	assert tomllib.loads(next(b for b in blocks('toml') if '[settings]' in b))['settings']['token'] == 'env:METER_TOKEN'


def test_the_polling_example():
	plugin = example('PowerMeter')()

	class Web:
		async def json(self, url, headers):
			assert url == 'http://meter.local/status'
			return {'watts': 420, 'today_wh': 5100}

		async def close(self):
			pass
	plugin.http = Web()
	assert asyncio.run(plugin.poll()) == 30
	assert float(plugin.realtime[CategoryItem('power.house.now')].value) == 420
	assert float(plugin.realtime[CategoryItem('power.house.today')].value) == 5.1


def test_the_example_that_listens():
	plugin = example('Doorbell')()
	plugin.setting = lambda name: 0

	async def ring():
		await plugin.onStart()
		_, writer = await asyncio.open_connection(*plugin.server.sockets[0].getsockname()[:2])
		for _ in range(100):
			await asyncio.sleep(0.01)
			if CategoryItem('door.rung') in plugin.realtime:
				break
		writer.close()
		await plugin.onStop()
	asyncio.run(ring())
	assert plugin.realtime[CategoryItem('door.rung')].value is not None


def test_the_list_example():
	code = next(b for b in blocks('python') if 'events.count' in b)
	space = {'events': [{'title': 'Dentist', 'start': 1000}]}
	exec(code, space)  # noqa: S102
	values = space['values']
	assert values['events.count'] == 1 and values['events.1.title'] == 'Dentist' and values['events.5.start'] is None
