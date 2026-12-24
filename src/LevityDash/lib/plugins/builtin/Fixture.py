"""Fixed values from a YAML scenario file, for repeatable design work. Dev only.

A real plugin's values change, and a render of a dashboard changes with them.
This plugin publishes the values in a scenario file and nothing else, so two
renders of the same item show the same numbers.

**It is off unless you turn it on.** Set ``LEVITYDASH_FIXTURE`` to a scenario
before the first LevityDash import:

	LEVITYDASH_FIXTURE=hot-clear-day

The value is a path to a YAML file, or the name of a file in
``docs/design-references/scenarios/``. With the variable unset this module
marks itself ``__disabled__``: the loader never builds the plugin, never reads
a scenario, and never writes ``Fixture.toml`` into the config directory. The
devtools take ``--scenario NAME`` and set the variable for you (see
``devtools/_seed.py``).

A scenario lists keys. Each key has a ``value`` (the current reading) and an
optional ``series`` (hourly values from 00:00 today; 24 values for today, or a
multiple of 24 for a forecast that runs on into the next days). A top-level
``start: -24`` moves the first hour of every series that many hours from
midnight today, so the scenario has a yesterday as well:

	name: hot-clear-day
	keys:
	  environment.temperature.temperature:
	    value: 96
	    unit: f
	    series: [71, 70, ...]

A key may also carry ``minutely: {hours: [47, 56], jitter: 0.6, seed: 1}``: the finer rows a real station and a
realtime feed leave in the history. Between those hours of the key's own ``series`` (counted like ``edit``'s) the plugin
writes one realtime snapshot a minute to the history store, the series interpolated and scaled by a repeatable ripple
of up to ``jitter`` either way, each stamped with its own time. A rain graph given only hourly values hides what per-minute rows do to it.

A scenario can build on another: ``extends: live-week`` starts from that scenario's keys, ``drop: [indoor., aircraft.]``
removes every key that starts with one of the prefixes, and a key listed again is merged over the base key. On a key
with a base series, ``edit`` changes it without copying it: a list of ``{hours: [from, to], scale: 1.5, offset: -2, set: 95}``
(hour numbers counted from the series' first hour, the end excluded; no ``hours`` means the whole series; ``set`` gives
``null`` for a gap). ``scale`` and ``offset`` also apply to a ``value``. This is how ``live-heat``, ``live-storm`` and
``live-missing`` are made from the real week without a second 200 KB copy of it.

``unit`` is a key from ``schema/units.py`` (``f``, ``c``, ``%%``, ``hPa``).
A compound unit is a pair, ``[mi, hr]``, and needs ``type: wind`` (or another
``unitDict['special']`` name). ``title`` is optional. A key that OpenMeteo also
publishes may leave out ``unit`` and ``title``: they come from the OpenMeteo
schema, in *its* units (Celsius, km/h). A key of your own always needs ``unit``.

The values go in as plugin data, so everything downstream is the real path:
schema, units, containers, the dispatcher, and the wire protocol.
"""
import os
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.plugins.ble import LifecyclePlugin
from LevityDash.lib.plugins.schema import LevityDatagram, SchemaSpecialKeys as tsk

#: The environment variable that turns this plugin on.
ENV_VAR = 'LEVITYDASH_FIXTURE'

log = LevityPluginLog.getChild('Fixture')

#: ``<repo>/docs/design-references/scenarios``. Only exists in a source checkout.
SCENARIO_DIR = Path(__file__).resolve().parents[5] / 'docs' / 'design-references' / 'scenarios'

_TIME_FORMAT = '%Y-%m-%dT%H:%M:%S'

if not os.environ.get(ENV_VAR, '').strip():
	# The loader skips a module with this attribute before it builds anything.
	__disabled__ = True


def findScenario(name: str) -> Path:
	"""A scenario by path, or by name from ``SCENARIO_DIR``."""
	candidate = Path(name).expanduser()
	for path in (candidate, SCENARIO_DIR / f'{name}.yaml', SCENARIO_DIR / name):
		if path.is_file():
			return path
	raise FileNotFoundError(f'no scenario {name!r}: tried {candidate} and {SCENARIO_DIR / (name + ".yaml")}')


def _edited(series: list, edits: list) -> list:
	"""``series`` with each edit of ``{hours, scale, offset, set}`` applied in order."""
	series = list(series)
	for edit in edits:
		low, high = edit.get('hours') or (0, len(series))
		for i in range(max(0, low), min(len(series), high)):
			if 'set' in edit:
				series[i] = edit['set']
			elif isinstance(series[i], (int, float)):
				series[i] = round(series[i] * edit.get('scale', 1) + edit.get('offset', 0), 4)
	return series


def _extend(scenario: dict, depth: int = 0) -> dict:
	"""Fold a scenario's ``extends`` base into it (see the module docstring)."""
	base = scenario.get('extends')
	if not base:
		return scenario
	if depth > 4:
		raise ValueError('scenarios extend each other too deeply')
	parent = _extend(loadScenario(str(base), _extending=True), depth + 1)
	keys = deepcopy(parent['keys'])
	for prefix in scenario.get('drop') or ():
		for key in [k for k in keys if k.startswith(prefix)]:
			del keys[key]
	for key, patch in (scenario.get('keys') or {}).items():
		patch = patch if isinstance(patch, dict) else {'value': patch}
		old = keys.get(key)
		if old is None:
			keys[key] = patch
			continue
		old = old if isinstance(old, dict) else {'value': old}
		merged = {**old, **{k: v for k, v in patch.items() if k not in ('edit', 'scale', 'offset')}}
		edits = list(patch.get('edit') or ())
		if 'scale' in patch or 'offset' in patch:
			edits.insert(0, {'scale': patch.get('scale', 1), 'offset': patch.get('offset', 0)})
		if edits and merged.get('series') is not None:
			merged['series'] = _edited(merged['series'], edits)
		if edits and isinstance(merged.get('value'), (int, float)) and 'value' not in patch:
			merged['value'] = _edited([merged['value']], [e for e in edits if 'hours' not in e])[0]
		keys[key] = merged
	out = {k: v for k, v in parent.items() if k not in ('keys', 'name', 'description', 'path')}
	out.update({k: v for k, v in scenario.items() if k not in ('keys', 'extends', 'drop')})
	out['keys'] = keys
	return out


def loadScenario(name: str, _extending: bool = False) -> dict:
	"""Read and check a scenario. Raises ``ValueError`` naming the problem."""
	path = findScenario(name)
	with open(path, 'r') as file:
		scenario = yaml.safe_load(file)
	if isinstance(scenario, dict) and scenario.get('extends') and not _extending:
		scenario['path'] = str(path)
		scenario = _extend(scenario)
	elif isinstance(scenario, dict) and _extending:
		scenario.setdefault('name', path.stem)
		scenario['path'] = str(path)
		return scenario
	if not isinstance(scenario, dict) or not isinstance(scenario.get('keys'), dict) or not scenario['keys']:
		raise ValueError(f'{path}: a scenario needs a non-empty `keys:` mapping')
	scenario.setdefault('name', path.stem)
	scenario['path'] = str(path)
	return scenario


def _openMeteoDefaults() -> Dict[str, dict]:
	"""``type``/``sourceUnit``/``title`` for every key OpenMeteo publishes."""
	from LevityDash.lib.plugins.builtin.OpenMeteo import schema as openMeteoSchema
	wanted = ('type', 'sourceUnit', 'title', 'description', 'dataKey', 'iconType', 'aliases')
	return {
		key: {field: value[field] for field in wanted if field in value}
		for key, value in openMeteoSchema.items()
		if isinstance(value, dict) and 'sourceUnit' in value and 'type' in value
	}


def _openMeteoAliases() -> dict:
	from LevityDash.lib.plugins.builtin.OpenMeteo import schema as openMeteoSchema
	return openMeteoSchema.get('aliases', {})


#: Named in the schema only so the datagram scopes keys; the identity itself
#: is passed to each datagram by `Fixture.publish`.
IDENTITY_KEY = '@fixtureIdentity'


def buildSchema(scenario: dict, epoch: bool = False) -> tuple[dict, Dict[str, str]]:
	"""The schema dict for a scenario, and ``{key: sourceKey}``.

	Each key's source key is its own flattened name, so the realtime and the
	series datagrams share one spelling.

	A scenario writes its times as local wall-clock text. A plugin that publishes
	live readings passes ``epoch=True`` and sends seconds instead: text cannot say
	which of the two 01:00s of the autumn clock change it means.
	"""
	defaults = _openMeteoDefaults()
	timeFormat = {'sourceUnit': 'epoch'} if epoch else {'sourceUnit': 'ISO8601', 'format': _TIME_FORMAT}
	schema: Dict[str, Any] = {
		'timestamp': {
			'type': 'datetime', **timeFormat,
			'title': 'Time', 'sourceKey': 'time', tsk.metaData: '@timestamp',
		},
		'dataMaps': {'forecast': {'hourly': 'hourly'}, 'realtime': {'realtime': ()}},
		# The condition icon and name read these, as OpenMeteo's do.
		'aliases': deepcopy(_openMeteoAliases()),
	}
	sourceKeys = {}
	for key, entry in scenario['keys'].items():
		entry = entry if isinstance(entry, dict) else {'value': entry}
		# A scenario key may carry an identity ('…temperature#bedroom'). The
		# schema is keyed by the base key, as getExact and getUnitMetaData
		# strip identity before every lookup, and `publish` scopes each value
		# to its identity per datagram, the way Govee does per device.
		identity = None
		if '#' in key:
			key, identity = key.split('#', 1)
		spec = deepcopy(defaults.get(key, {}))
		spec.update({k: v for k, v in entry.items() if k in ('type', 'sourceUnit', 'title', 'description', 'kwargs', 'dataKey', 'iconType', 'aliases')})
		if 'unit' in entry:
			default = spec.get('sourceUnit')
			if isinstance(entry['unit'], str) and isinstance(default, (list, tuple)) and len(default) == 2:
				# A rate or a daily total (`['mm', 'day']`) keeps its time unit when the
				# scenario names only the amount. A bare `in` made a plain inch, which
				# the length localisation then turned into miles on some runs.
				spec['sourceUnit'] = [entry['unit'], default[1]]
			else:
				spec['sourceUnit'] = entry['unit']
		if 'sourceUnit' not in spec:
			raise ValueError(f'{key}: no `unit`, and OpenMeteo does not publish this key')
		spec.setdefault('type', 'measurement')
		spec.setdefault('title', key.rsplit('.', 1)[-1])
		spec['sourceKey'] = key.replace('.', '_')
		sourceKeys[f'{key}#{identity}' if identity else key] = spec['sourceKey']
		schema.setdefault(key, spec)
		if identity:
			schema['identityKey'] = IDENTITY_KEY
	return schema, sourceKeys


class Fixture(LifecyclePlugin, realtime=True, hourly=True, logged=False):
	"""Publishes one scenario. See the module docstring."""

	name = 'Fixture'

	__defaultConfig__ = """
	[plugin]
	enabled = true
	"""

	def __init__(self):
		self.scenario = loadScenario(os.environ[ENV_VAR].strip())
		self.schema, self._sourceKeys = buildSchema(self.scenario)
		super().__init__()
		log.info(f"Fixture: scenario {self.scenario['name']!r} from {self.scenario['path']}")

	@property
	def places(self) -> Dict[str, str]:
		"""``{identity: place}`` from the scenario's optional ``places:`` mapping."""
		from LevityDash.lib.plugins.places import normalizePlace
		return {str(identity): normalizePlace(place) for identity, place in (self.scenario.get('places') or {}).items()}

	# The values are fixed, so there is nothing to keep running. `start()` runs
	# on the plugin's own thread (see `PluginThread`), publishes once and returns.
	# `LifecyclePlugin.start` would park a loop in the default executor, whose
	# thread keeps the process alive after a one-shot render has finished.
	def start(self):
		self.publish()
		self._running = True
		return self

	def stop(self, callback=None):
		self._running = False
		if callback is not None:
			callback()

	def publish(self) -> None:
		"""Push the realtime values and today's hourly series into the observations.

		One realtime and one hourly datagram per identity, so each scoped value
		lands on its own key.
		"""
		keys = self.scenario['keys']
		now = datetime.now().replace(microsecond=0)
		midnight = now.replace(hour=0, minute=0, second=0)
		anchor = self.scenario.get('date')
		if anchor:
			day = str(anchor)[:10]
			midnight = datetime.strptime(day, '%Y-%m-%d').replace(tzinfo=now.tzinfo)
		# One time axis for every series: the longest one sets how many days it holds.
		longest = max((len(e['series']) for e in keys.values() if isinstance(e, dict) and e.get('series') is not None), default=24)
		# `start: -24` begins every series that many hours from midnight today, so a board has a
		# yesterday to look back on (`at(key, -24h)`, a graph of the last day).
		start = int(self.scenario.get('start', 0) or 0)
		first = midnight + timedelta(hours=start)
		times = [(first + timedelta(hours=h)).strftime(_TIME_FORMAT) for h in range(max(24, longest))]
		hourFloat = (now - first).total_seconds() / 3600
		hourNow = int(hourFloat // 1)

		groups: Dict[str | None, list] = {}
		for key, entry in keys.items():
			sourceKey, identity = self._sourceKeys[key], key.partition('#')[2] or None
			groups.setdefault(identity, []).append((key, sourceKey, entry))

		values = series = 0
		for identity, items in groups.items():
			realtime = {'time': now.strftime(_TIME_FORMAT)}
			hourly = {'time': times}
			for key, sourceKey, entry in items:
				value = entry.get('value') if isinstance(entry, dict) else entry
				if value is None and isinstance(entry, dict) and entry.get('series') and 0 <= hourNow < len(entry['series']):
					value = entry['series'][hourNow]
					ahead = entry['series'][hourNow + 1] if hourNow + 1 < len(entry['series']) else None
					if entry.get('interpolate') and isinstance(value, (int, float)) and isinstance(ahead, (int, float)):
						value = round(value + (ahead - value) * (hourFloat - hourNow), 4)
				if value is not None:
					realtime[sourceKey] = value
				hours = entry.get('series') if isinstance(entry, dict) else None
				if hours is not None:
					if len(hours) == 0 or len(hours) % 24:
						raise ValueError(f'{key}: `series` needs a multiple of 24 hourly values, got {len(hours)}')
					# A shorter series than the axis ends where its data ends.
					hourly[sourceKey] = list(hours) + [None] * (len(times) - len(hours))
			datagram = LevityDatagram(realtime, schema=self.schema, dataMap=self.schema.dataMaps['realtime'], static=False, identity=identity)
			self.realtime.update(datagram)
			values += len(realtime) - 1
			if len(hourly) > 1:
				datagram = LevityDatagram({'hourly': hourly}, schema=self.schema, dataMap=self.schema.dataMaps['forecast'], identity=identity)
				self.hourly.update(datagram)
				series += len(hourly) - 1

		minutes = self._publishMinutely(keys, groups, first)
		log.info(f"Fixture: published {values} values, {series} series, {minutes} minutely rows")

	def _publishMinutely(self, keys: dict, groups: dict, first: datetime) -> int:
		"""The `minutely` rows of every key that asks for them, written to the history as realtime snapshots.

		That is where a real board's past comes from: the plugin's own series keeps the latest reading, and a graph is
		seeded with what the history holds (`MeasurementTimeSeries.backfill`). So the rows go in the store, and a
		render with no store (history off) shows none of them.
		"""
		import random
		from LevityDash.lib.plugins import history
		store = history.historyStore()
		count = 0
		for identity, items in groups.items():
			rows: Dict[int, dict] = {}
			for key, sourceKey, entry in items:
				spec = entry.get('minutely') if isinstance(entry, dict) else None
				hours = entry.get('series') if isinstance(entry, dict) else None
				if not spec or not hours:
					continue
				low, high = (int(h) for h in spec.get('hours', (0, len(hours) - 1)))
				rng = random.Random(f"{spec.get('seed', 0)}:{key}")
				jitter = float(spec.get('jitter', 0.5))
				for minute in range(low * 60, high * 60):
					here, ahead = hours[minute // 60], hours[min(minute // 60 + 1, len(hours) - 1)]
					if not isinstance(here, (int, float)) or not isinstance(ahead, (int, float)):
						continue
					value = here + (ahead - here) * (minute % 60) / 60
					rows.setdefault(minute, {})[key.partition('#')[0]] = round(max(0.0, value * (1 + rng.uniform(-jitter, jitter))), 4)
			if store is None:
				continue
			for minute, values in sorted(rows.items()):
				store.write(self.name, first + timedelta(minutes=minute), values, stream=history.REALTIME)
				count += 1
		return count


__plugin__ = Fixture
