---
status: DONE
priority: high
depends_on: []
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:00:00Z"
updated: "2026-12-27T15:39:39Z"
---

# One small plugin base class, and two value bugs

Written 12-27 by the thread "Rethink how LevityDash handles plugins". **Neal approved the names and said go on 12-27.** Do this before 28 and every source task.

Keep the data side as it is: schema and units, dispatcher and source ranking, history, watchdog, wire protocol. This task only changes what a plugin author has to write, and fixes two bugs.

## Bugs (reproduced 12-27 on dev fe461575 with a toy realtime plugin)
1. **One bad value breaks a key until restart.** Publish 1, then `"unavailable"`, then 5 on a key with unit `W`: the second and every later publish raise `AttributeError: type object 'str' has no attribute 'dimension'`. Likely cause: `ObservationDict.__setitem__` (`lib/plugins/observation.py`, ~1442) reads `existing.value` to compare before it assigns, so a stored bad value raises before it can be replaced. Fix: a value that does not fit its unit must be rejected before it is stored (one log line naming the plugin, key and value), publish no value, and never affect other keys in the batch.
2. **A plugin cannot say "no value now".** `None` is dropped in `LevityDatagram.replaceKeys` (`lib/plugins/schema/__init__.py`) unless the key is in `nullAllowedKeys`, so the old value stays. An explicit `None` from the new base class should clear the key and reach displays as the no-value state, in live and in remote mode (check the wire codec). Keep today's behaviour for existing weather plugins, whose responses contain incidental nulls.

Also seen: a list value raises `TypeError: unhashable type`. Reject it cleanly, as in bug 1. A list type is out of scope.

## Why a base class
- `Host`, `Aircraft`, `Astronomy` and `Mock` import `buildSchema` from `builtin/Fixture.py`, a dev-only plugin, and each repeats the same ticker, datagram and scenario-key code.
- The start/stop loop exists in `LifecyclePlugin` (in `ble.py`, an odd home), but `OpenMeteo`, `OpenWeatherMap`, `PirateWeather` and `WeatherFlow` each hand-write their own.
- `web/rest.py` `REST.getData` refuses to fetch without a `[Location]` and only does GET. `Aircraft`, a polling plugin, bypasses it with `urllib` and its own threads.

## What to build
A module such as `lib/plugins/api.py`, the only import a plugin needs. Names are open; the shape is not:

```python
class Power(PollingPlugin):
	keys = {'power.house.now': Key('W', 'House power')}
	interval = 30

	async def fetch(self):
		data = await self.http.json('http://meter.local/status')
		return {'power.house.now': data['watts']}

__plugin__ = Power
```

- `SourcePlugin`: `keys`, `publish({key: value})`, `declare({key: Key})` to add keys while running, and `onStart`/`onStop`. Move `LifecyclePlugin` out of `ble.py`, leaving an import behind.
- `PollingPlugin(SourcePlugin)`: `interval`, `fetch()`, backoff on failure, `Retry-After`, one log line per new failure rather than per poll, a timeout per fetch, and `refreshPeriod` set for the watchdog. A plugin can change its next wait (Aircraft needs this).
- `self.http`: a small aiohttp helper with any method, headers, auth and timeout. It records raw responses with `history.recordRaw` and never logs secrets. `requires_location = True` is opt-in.
- `declare()` must build a new `Schema` and swap it: adding an entry to a live schema was silently ignored in the test, while swapping the whole schema worked. Test it through the dispatcher and remote mode too, which the 12-27 test did not cover.
- `publish()` takes plain values and builds the datagram, the timestamp and the scenario-key skip itself.
- Move `buildSchema` out of `Fixture.py` into the plugin package. The OpenMeteo defaults it merges in stay with Fixture, so a non-weather plugin inherits no weather schema.
- Time series (hourly, daily): leave the existing route available. Do not force the weather plugins onto the new class.

Port `Host`, `Astronomy`, `Mock` and `Aircraft` to it with their keys unchanged. Leave `OpenMeteo`, `PirateWeather`, `OpenWeatherMap`, `WeatherFlow` and `Govee` alone here.

## Done when
- Both bugs have regression tests, including number, bad text, number again.
- The four ported plugins publish the same keys and values as before, and their existing tests pass.
- The example above works as written.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`.
