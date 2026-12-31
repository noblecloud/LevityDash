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

A scenario can also give the history store daily rows, which is what a heatmap (or a daily-total query) reads:

	history:
	  end: '2026-10-07'                 # last day (default: the `date:` anchor, else today)
	  keys:
	    garden.watered: [0, 1, null, 1, ...]   # one value per day, oldest first; null is missing
	    garden.visitors: {step: hour, values: [0, 0, ...]}  # hourly values for an hour-by-day layout

Each non-null value is written at local noon of its day in the `log` stream under this plugin's name, so
`history.aggregate` sees it like a plugin that recorded a reading every day. It is made-up data for design and tests;
keep it private (a garden or a build count, never a person's health or home).

A scenario can build on another: ``extends: live-week`` starts from that scenario's keys, ``drop: [indoor., aircraft.]``
removes every key that starts with one of the prefixes, and a key listed again is merged over the base key. On a key
with a base series, ``edit`` changes it without copying it: a list of ``{hours: [from, to], scale: 1.5, offset: -2, set: 95}``
(hour numbers counted from the series' first hour, the end excluded; no ``hours`` means the whole series; ``set`` gives
``null`` for a gap). ``scale`` and ``offset`` also apply to a ``value``. This is how ``live-heat``, ``live-storm`` and
``live-missing`` are made from the real week without a second 200 KB copy of it.

A top-level ``history:`` mapping seeds the saved history of a key, for scenarios that exercise the usual-range
functions: each entry is ``{dates: [ISO start dates], step: 1d, values: [...]}`` and writes ``values`` on every start
date at ``step`` apart in the scenario's own unit (``normal.yaml``). It goes into the history store, so the usual-range
expressions and strips have something to compare with.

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
from typing import Dict, Optional

import yaml

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.plugins.lifecycle import LifecyclePlugin
from LevityDash.lib.plugins.schema import LevityDatagram
from LevityDash.lib.plugins.schema.builder import buildSchema as _buildSchema, TIME_FORMAT as _TIME_FORMAT

#: The environment variable that turns this plugin on.
ENV_VAR = 'LEVITYDASH_FIXTURE'

log = LevityPluginLog.getChild('Fixture')

#: ``<repo>/docs/design-references/scenarios``. Only exists in a source checkout.
SCENARIO_DIR = Path(__file__).resolve().parents[5] / 'docs' / 'design-references' / 'scenarios'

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


def buildSchema(scenario: dict, epoch: bool = False) -> tuple[dict, Dict[str, str]]:
	"""The schema dict for a scenario, and ``{key: sourceKey}``: `schema.builder.buildSchema` with OpenMeteo's units and
	titles for the keys a scenario writes without them, and its aliases for the condition icon and name."""
	return _buildSchema(scenario['keys'], epoch=epoch, defaults=_openMeteoDefaults(), aliases=_openMeteoAliases())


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
		seeded = self._publishHistory(keys)
		log.info(f"Fixture: published {values} values, {series} series, {minutes} minutely rows, {seeded} history rows")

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

	def _publishHistory(self, keys: dict) -> int:
		"""Seed the stored history from the scenario's top-level `history:` mapping, for the usual-range functions.

		Each entry is `{dates: [ISO dates], step: 1d, values: [...]}`: `values` repeated on every date at `step`
		apart. Dates without an offset are local. The rows go in as realtime snapshots of this plugin, in the
		scenario's own unit.
		"""
		spec = self.scenario.get('history')
		if not isinstance(spec, dict) or not spec:
			return 0
		if isinstance(spec.get('keys'), dict):
			return self._publishHistoryDays(keys, spec)
		import re
		from LevityDash.lib.plugins import history
		store = history.historyStore()
		if store is None:
			return 0
		steps = {'s': 1, 'm': 60, 'h': 3600, 'd': 86400, 'w': 604800}
		count = 0
		for key, blocks in spec.items():
			if key not in keys:
				raise ValueError(f'history for unknown scenario key {key!r}')
			text = key.partition('#')[0]
			for block in blocks if isinstance(blocks, list) else [blocks]:
				values = block.get('values') or []
				stepText = str(block.get('step', '1d')).strip()
				match = re.fullmatch(r'([\d.]+)\s*([smhdw])', stepText)
				if not match:
					raise ValueError(f'{key}: history step {stepText!r} must look like 1d or 6h')
				step = float(match.group(1)) * steps[match.group(2)]
				for dateText in block.get('dates') or ():
					start = datetime.fromisoformat(str(dateText))
					if start.tzinfo is None:
						start = start.astimezone()
					store.put([
						history.Sample(self.name, history.REALTIME, text, (start + timedelta(seconds=i * step)).timestamp(), value)
						for i, value in enumerate(values) if value is not None
					])
					count += len(values)
		return count

	def _publishHistoryDays(self, keys: dict, spec: dict) -> int:
		"""The scenario's top-level `history:` daily rows, written once to the store (a heatmap's data)."""
		spec = self.scenario.get('history')
		if not isinstance(spec, dict):
			return 0
		entries = spec.get('keys')
		if not isinstance(entries, dict):
			return 0
		known = {key.partition('#')[0] for key in keys}
		unknown = sorted(key for key in entries if key.partition('#')[0] not in known)
		if unknown:
			raise ValueError(f'history: keys not in the scenario: {", ".join(unknown)}')
		now = datetime.now().replace(microsecond=0)
		tz = now.tzinfo
		anchor = spec.get('end') or self.scenario.get('date')
		if anchor:
			end = datetime.strptime(str(anchor)[:10], '%Y-%m-%d').date()
		else:
			end = now.date()
		from LevityDash.lib.history import Sample
		from LevityDash.lib.plugins import history as historyModule
		samples = []
		for key, entry in entries.items():
			if isinstance(entry, dict):
				values = entry.get('values')
				step = str(entry.get('step', 'day')).strip().lower()
			else:
				values = entry
				step = 'day'
			if not isinstance(values, (list, tuple)):
				raise ValueError(f'history.{key} needs a list of values or {{step: day|hour, values: [...]}}')
			text = key.partition('#')[0]
			if step == 'hour':
				first = datetime.combine(end, datetime.min.time(), tzinfo=tz) - timedelta(hours=len(values) - 1)
				for offset, value in enumerate(values):
					if value is None:
						continue
					samples.append(Sample(self.name, historyModule.LOG, text, (first + timedelta(hours=offset)).timestamp(), value))
				continue
			if step != 'day':
				raise ValueError(f'history.{key}.step must be day or hour, not {step!r}')
			first = end - timedelta(days=len(values) - 1)
			for offset, value in enumerate(values):
				if value is None:
					continue
				when = datetime.combine(first + timedelta(days=offset), datetime.min.time().replace(hour=12), tzinfo=tz)
				samples.append(Sample(self.name, historyModule.LOG, text, when.timestamp(), value))
		if not samples:
			return 0
		store = historyModule.historyStore()
		if store is None:
			return 0
		store.put(samples)
		return len(samples)


__plugin__ = Fixture
