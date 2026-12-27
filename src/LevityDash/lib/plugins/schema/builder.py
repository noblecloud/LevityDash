"""Build the schema dict a plugin hands to `Schema` from a flat `{key: {unit, title, ...}}` mapping.

`Fixture` (scenarios) and `api.SourcePlugin` share it. Nothing here knows about weather: Fixture passes OpenMeteo's
entries as `defaults`, a plugin passes none.
"""
from copy import deepcopy
from typing import Any, Dict, Mapping, Optional

from LevityDash.lib.plugins.schema import SchemaSpecialKeys as tsk

__all__ = ['buildSchema', 'IDENTITY_KEY', 'TIME_FORMAT']

#: How a scenario writes a time: local wall-clock text.
TIME_FORMAT = '%Y-%m-%dT%H:%M:%S'

#: Named in the schema only so the datagram scopes keys; the identity itself is passed to each datagram by whoever
#: publishes it.
IDENTITY_KEY = '@fixtureIdentity'

#: The fields of an entry that go into the schema as they are. `unit` is the short spelling of `sourceUnit`.
FIELDS = ('type', 'sourceUnit', 'title', 'description', 'kwargs', 'dataKey', 'iconType', 'aliases', 'shape', 'choices')


def buildSchema(entries: Mapping[str, Any], epoch: bool = True, defaults: Optional[Mapping[str, dict]] = None,
		aliases: Optional[dict] = None) -> tuple[dict, Dict[str, str]]:
	"""The schema dict for `entries`, and `{key: sourceKey}`.

	Each key's source key is its own flattened name, so the realtime and the series datagrams share one spelling.

	With `epoch` times are seconds. Without it they are local wall-clock text, as a scenario writes them; text cannot say
	which of the two 01:00s of the autumn clock change it means, so nothing live should use it.

	`defaults` holds `{key: spec}` an entry may leave out (its unit, title and type).
	"""
	defaults = defaults or {}
	timeFormat = {'sourceUnit': 'epoch'} if epoch else {'sourceUnit': 'ISO8601', 'format': TIME_FORMAT}
	schema: Dict[str, Any] = {
		'timestamp': {
			'type': 'datetime', **timeFormat,
			'title': 'Time', 'sourceKey': 'time', tsk.metaData: '@timestamp',
		},
		'dataMaps': {'forecast': {'hourly': 'hourly'}, 'realtime': {'realtime': ()}},
		'aliases': deepcopy(aliases) if aliases else {},
	}
	sourceKeys = {}
	for key, entry in entries.items():
		entry = entry if isinstance(entry, Mapping) else {'value': entry}
		# A key may carry an identity ('…temperature#bedroom'). The schema is keyed by the base key, as getExact and
		# getUnitMetaData strip identity before every lookup, and whoever publishes scopes each value to its identity,
		# the way Govee does per device.
		key, _, identity = key.partition('#')
		spec = deepcopy(dict(defaults.get(key, {})))
		spec.update({k: deepcopy(v) for k, v in entry.items() if k in FIELDS})
		if 'unit' in entry:
			default = spec.get('sourceUnit')
			if isinstance(entry['unit'], str) and isinstance(default, (list, tuple)) and len(default) == 2:
				# A rate or a daily total (`['mm', 'day']`) keeps its time unit when the entry names only the amount. A
				# bare `in` made a plain inch, which the length localisation then turned into miles on some runs.
				spec['sourceUnit'] = [entry['unit'], default[1]]
			else:
				spec['sourceUnit'] = entry['unit']
		if 'sourceUnit' not in spec:
			raise ValueError(f'{key}: no `unit`, and there is no default for this key')
		spec.setdefault('type', 'measurement')
		spec.setdefault('title', key.rsplit('.', 1)[-1])
		spec['sourceKey'] = key.replace('.', '_')
		sourceKeys[f'{key}#{identity}' if identity else key] = spec['sourceKey']
		schema.setdefault(key, spec)
		if identity:
			schema['identityKey'] = IDENTITY_KEY
	return schema, sourceKeys
