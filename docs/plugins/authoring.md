# Write a plugin

A plugin talks to something and brings its data to your boards. This page takes you from an empty folder to a key on a board. If your source is a web address that answers in JSON, you may not need code at all: see [JSON](config/plugins.md) first.

## The words

| Word | Means |
| --- | --- |
| **Plugin** | Talks to something and brings data in: a weather station, a printer, a mail server. |
| **Extension** | Gives LevityDash a new ability: items, effects, or displays (new places to show a board). The manifest can name one, but its code is not run yet. |
| **Pack** | Themes, dashboards, presets and icons. No code. |
| **Add-on** | Any of the three. |

An add-on is named for its main job and can carry the others: a plugin may bring a card for its data. All three install the same way.

## Start from the template

Copy `templates/plugin/folder-watch` from the LevityDash repository and check that it works before you change anything:

```bash
cp -r templates/plugin/folder-watch ~/my-plugins/power-meter
poetry run python src/LevityDash/devtools/check_addon.py ~/my-plugins/power-meter
```

The check says that the folder is called `power-meter` while the id is still `folder-watch`. Change `id` in `plugin.toml`, and you are on your way. The check runs in a throwaway config, so your own boards and settings are safe.

## A whole plugin

```
power-meter/
	plugin.toml     what it is
	power.py        the code
	presets/        optional: cards for its data
	config.toml     your settings; LevityDash writes it when the plugin is turned on
```

`plugin.toml`, the manifest:

```toml
id = "power-meter"
name = "Power meter"
version = "0.1.0"
api = 1
entry = "power.py"
description = "What the house is using now, from a meter on the network"
license = "GPL-3.0-only"
keys = ["power.*"]
needs = ["network"]
```

`power.py`:

```python
from LevityDash.lib.plugins.api import Key, PollingPlugin


class PowerMeter(PollingPlugin):
	keys = {
		'power.house.now': Key('W', 'House power'),
		'power.house.today': Key('kWh', 'Used today'),
		'power.house.state': Key('text', 'Meter'),
	}
	settings = {'host': 'meter.local', 'token': '', 'interval': 30}

	async def fetch(self):
		data = await self.http.json(
			f'http://{self.setting("host")}/status',
			headers={'Authorization': f'Bearer {self.setting("token")}'},
		)
		return {
			'power.house.now': data['watts'],
			'power.house.today': data['today_wh'] / 1000,
			'power.house.state': data.get('state'),
		}


__plugin__ = PowerMeter
```

That is all of it. A plugin imports `LevityDash.lib.plugins.api` and nothing else from LevityDash: that module is what stays the same between versions. The timer, the time limit, the retries and the log lines come with `PollingPlugin`.

## Install it

1. Put the folder in `plugins/` in your LevityDash config folder. The folder must have the same name as the `id`.
2. Start LevityDash and turn it on under **Plugins, My add-ons**. The first time, this writes `config.toml` with your settings in it.
3. Fill in `config.toml`, then turn the plugin off and on again.

You can also write `config.toml` yourself:

```toml
[plugin]
enabled = true

[settings]
host = "10.0.0.7"
token = "env:METER_TOKEN"
```

If a [separate backend](getting-started.md) runs your plugins, the folder goes on that machine, and the backend has to be restarted after you turn the plugin on. Put the folder on the display's machine too if it brings presets or themes. Its code is not run there.

A single file `plugins/power.py` works as well, with `plugins/power.toml` for its settings. It is meant for something small of your own: without a manifest it cannot bring presets or say what it needs.

> [!WARNING]
> **There is no sandbox.** A plugin runs with your rights: it can read your files and use your network. That is why one is off until you turn it on. Read the code of a plugin that is not yours, or trust who wrote it, before you do.

## Keys

A key is words with dots, from the general to the exact: `power.house.now`. Put yours under one clear first word. Use a name that LevityDash has already (`indoor.temperature.temperature`) when your source measures the same thing, and boards made for that key work with it.

`Key(unit, title)` says what the key holds:

| Unit | For |
| --- | --- |
| `'W'`, `'kWh'`, `'c'`, `'f'`, `'%'`, `'hPa'`, `'km'`, ... | a measurement. A board shows it in the unit the person prefers. All of them: `lib/plugins/utils.py` |
| `('mi', 'hr')` | a rate; `Key(('mi', 'hr'), 'Wind', type='wind')` for wind |
| `'number'` | a number with no unit: a count, an index |
| `'text'` | words |
| `'time'` | a moment: seconds since 1970, an ISO text or a `datetime` with a time zone |
| `'bool'` | on or off |

A unit that LevityDash does not know is refused when the plugin loads, with the nearest one it does know.

A percentage is the number a person reads, 45.8 for 45.8 %. If your source says 0.458, write `Key('%', 'Battery', fraction=True)`.

Keys you only learn from the source are added while running: `self.declare({'power.garage.now': Key('W', 'Garage')})`.

### Several of the same thing

Name the device after a `#`: `self.publish({'home.temperature#attic': 21, 'home.temperature#cellar': 14})`, with `home.temperature` in `keys`.

### Lists

A key holds one value. For the five next events, publish numbered slots from 1 and a count, and empty the slots you do not fill:

```python
values = {'events.count': len(events)}
for n in range(1, 6):
	event = events[n - 1] if n <= len(events) else None
	values[f'events.{n}.title'] = event['title'] if event else None
	values[f'events.{n}.start'] = event['start'] if event else None
```

### Places on a map

Lightning strikes, ships, sightings: things with a place are published as points, under one key.

```python
keys = {'ships.points': Points('Ships', keep=900)}

self.publishPoints('ships.points', [
	{'id': '244660000', 'lat': 52.4, 'lon': 4.9, 'heading': 80, 'speed': 6.2, 'label': 'Tern', 'extra': {'kind': 'cargo'}},
])
```

A point needs `lat` and `lon`. It may have `time` (seconds since 1970 or a `datetime`, now when left out), `id`, `heading` (degrees), `speed` (m/s), `altitude` and `radius` (metres), `label`, `weight` and `extra`, a flat dict of your own.

- **With an `id`** it is a thing that moves: the new point replaces the old one, and `gone=['244660000']` takes it away.
- **Without** it is something that happened, and is always added. A feed that repeats old events in each answer needs ids, or every event is added again.

A point leaves by itself `keep` seconds after its `time`, and `limit` (500) drops the oldest. Events are kept in the saved history and come back after a restart; for points with an id, ask for that with `history=True`.

## No reading

Publish `None` when the source has no reading now: the sensor is away, the printer is off. The board shows an empty value, and a `when:` on the key is not met. **Never publish 0 or a word in its place**: 0 °C is a temperature.

A value that does not fit its unit, such as `'unavailable'` for a temperature, counts as `None` and is logged once. It does not hold up the other keys. A key you leave out of the answer keeps its last value.

When `fetch` fails, raise or let the error through. The last readings stay, the log says it once, and the next try comes later each time, up to five minutes.

## Settings and secrets

`settings` names the settings and their defaults, and `self.setting('host')` reads one, as the type its default has. `interval` is read for you.

- A password or a token is a setting, never in the code. Anyone can write `env:NAME` as its value to keep it out of the file.
- Do not log a secret or a whole URL. `self.http` errors are safe to log: they leave out the query, the login and long parts of the path. `redactUrl(url)` does the same for your own lines.
- For a list of things to watch, read a whole section: `self.settingsTable('sources')` gives `[sources.NAME]` tables as they are.

## Sources that are not asked on a timer

`SourcePlugin` is the base without the timer. Override `onStart` and `onStop`, and publish when something happens:

```python
import asyncio
import time

from LevityDash.lib.plugins.api import Key, SourcePlugin


class Doorbell(SourcePlugin):
	keys = {'door.rung': Key('time', 'Last ring')}
	settings = {'port': 9000}

	async def onStart(self):
		self.server = await asyncio.start_server(self.heard, '127.0.0.1', self.setting('port'))

	async def onStop(self):
		self.server.close()

	async def heard(self, reader, writer):
		self.publish({'door.rung': time.time()})
		writer.close()


__plugin__ = Doorbell
```

- `onStart` has to return. Start a task for something that goes on.
- A callback from another thread hands its values over: `self.loop.call_soon_threadsafe(self.publish, values)`.
- To ask several things, each with its own pace and retries, call `self.every(60, self.fetchOne, 'the name for the log')` in `onStart` once for each.

## A library your plugin needs

Name it in the manifest: `packages = ["paho-mqtt>=2"]`. LevityDash never installs anything. Until the package is there the plugin stays off, and the menu and the log say which one is missing. Install it in the environment LevityDash runs in, `poetry run pip install "paho-mqtt>=2"`.

## Bring a card

A preset in `presets/` is used as `preset: power-meter/card`. Keep it plain and let the theme colour it (`$text`, `$muted`, `$accent`). [Presets](config/dashboard/presets.md) has the format. Themes, dashboards and icons work the same way, each in the folder the manifest names. Inside your add-on, write the full name of another of its presets or themes, `power-meter/row`, not `row`.

Most plugins do not need one: the built-in presets take any key.

## Test it

- `check_addon.py FOLDER` reads the manifest, loads the code, runs it for ten seconds and lists every key with its value and what was logged. `--set host=10.0.0.7` changes a setting for that run, `--seconds 60` runs it longer.
- Test `fetch` without the network: the template has two tests to start from. Give the plugin a stand-in for `self.http`.
- To design a board without your source, write a [scenario](design-guide.md) with made-up values for your keys and render the board on it.

## The manifest

| Entry | |
| --- | --- |
| `id` | the name of the folder, of the source on a board and in front of its presets. Letters, digits, `-` and `_` |
| `kind` | `plugin` (when left out), `extension` or `pack` |
| `api` | the plugin API it is written for, now `1`. Needed when there is code |
| `entry` | the file with the code |
| `name`, `version`, `description`, `author`, `license`, `homepage` | for people who are choosing one |
| `keys` | what it publishes, as patterns: `["power.*"]` |
| `needs` | `display`, `network`, `internet`, `bluetooth`, `zigbee`, `z-wave`, `serial`, `sensor`, `platform-specific`. Shown, not checked |
| `packages` | Python packages it imports. Checked |
| `presets`, `themes`, `dashboards`, `icons` | folders of files it brings |
| `[extends]` | `items`, `effects`, `displays`: the new abilities of an extension. Listed, not loaded yet |

An entry it does not know is an error, so a typing mistake is not passed over. `api` goes up only when a plugin written for the old one would break.

## Licence

LevityDash is under the GPLv3, with a commercial licence beside it ([licensing](https://github.com/noblecloud/LevityDash/blob/dev/LICENSING.md)). A plugin you write for yourself and do not pass on can have any licence or none. A plugin you share is loaded into LevityDash and uses its code, so give it the GPLv3 or a licence that goes with it, such as MIT, BSD or Apache 2.0. This is a plain reading of the GPL and not legal advice.
