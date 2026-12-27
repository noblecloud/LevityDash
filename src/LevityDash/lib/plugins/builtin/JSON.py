"""Any web address that answers in JSON becomes keys, from the config alone. Docs: `docs/config/plugins/JSON.md`.

	# plugins/JSON.toml
	[plugin]
	enabled = true

	[sources.nas]
	url = "http://nas.local/api/status"
	interval = 30
	bearer = "env:NAS_TOKEN"

	[sources.nas.keys]
	"nas.cpu.temperature" = { path = "sensors[name=cpu].value", unit = "c", title = "CPU" }

Each source is asked on its own timer. A source or a key that is written wrong is named in the log and left out; the others
run.
"""
import re
from dataclasses import dataclass, field
from difflib import get_close_matches
from functools import partial
from typing import Any, Dict, Mapping, Optional, Tuple

from LevityDash.lib.plugins.api import Key, Missing, SourcePlugin, parsePath, pick

_KEY_NAME = re.compile(r'[A-Za-z_][\w-]*(\.[\w-]+)+(#[\w-]+)?')
_SOURCE_OPTIONS = ('url', 'interval', 'method', 'headers', 'query', 'body', 'bearer', 'username', 'password', 'timeout',
	'verify-tls', 'history', 'answer', 'enabled', 'keys')
_KEY_OPTIONS = ('path', 'pattern', 'unit', 'title', 'type', 'description', 'fraction', 'scale', 'offset', 'map')


def _known(options: Mapping[str, Any], known: Tuple[str, ...], where: str) -> None:
	for name in options:
		if name not in known:
			near = get_close_matches(name, known, n=1)
			raise ValueError(f'{where}: {name!r} is not a setting' + (f', did you mean {near[0]!r}?' if near else f'; known: {", ".join(known)}'))


def _number(value: Any, where: str) -> float:
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		raise ValueError(f'{where} must be a number, not {value!r}')
	return value


@dataclass
class Field:
	"""One key: where its value is in the answer, and what is done to it."""
	name: str
	key: Key
	path: Optional[str]
	pattern: Optional[re.Pattern]
	scale: float = 1
	offset: float = 0
	map: Dict[str, Any] = field(default_factory=dict)

	@classmethod
	def read(cls, name: str, options: Any, text: bool) -> 'Field':
		if not _KEY_NAME.fullmatch(name):
			raise ValueError(f'{name!r} is not a key name: write words with dots between them, such as "nas.cpu.load"')
		if not isinstance(options, dict):
			raise ValueError(f'{name}: write {{ path = "...", unit = "..." }}, not {options!r}')
		_known(options, _KEY_OPTIONS, name)
		if 'unit' not in options:
			raise ValueError(f'{name} needs a unit; "number" for none, "text" for words')
		unit = options['unit']
		key = Key(tuple(unit) if isinstance(unit, list) else unit, **{n: options[n] for n in ('title', 'type', 'description', 'fraction') if n in options})
		where = 'pattern' if text else 'path'
		if not isinstance(options.get(where), str) or ('path' if text else 'pattern') in options:
			raise ValueError(f'{name} needs a {where}' + (', since its source answers in text' if text else ''))
		if text:
			try:
				path, pattern = None, re.compile(options['pattern'], re.DOTALL)
			except re.error as e:
				raise ValueError(f'{name}: the pattern cannot be read: {e}') from None
		else:
			path, pattern = options['path'], None
			parsePath(path)
		if not isinstance(words := options.get('map', {}), dict):
			raise ValueError(f'{name}: map must be {{ word = value }}, not {words!r}')
		return cls(name, key, path, pattern, _number(options.get('scale', 1), f'{name}: scale'), _number(options.get('offset', 0), f'{name}: offset'), words)

	def value(self, answer: Any) -> Any:
		"""This key's value in `answer`. Raises `Missing` when it is not there, ValueError when it cannot be worked out."""
		if self.pattern is None:
			value = pick(answer, self.path)
		else:
			found = self.pattern.search(answer)
			if found is None:
				raise Missing(self.pattern.pattern)
			value = found[1] if self.pattern.groups else found[0]
		if self.map:
			word = str(value).lower() if isinstance(value, bool) else str(value)
			value = self.map.get(word, value)
		if value is not None and (self.scale != 1 or self.offset):
			if isinstance(value, (dict, list, bool)):
				raise ValueError(f'{value!r:.60} is not a number')
			value = float(value) * self.scale + self.offset
		return value


@dataclass
class Source:
	"""One address, how to ask it, and the keys in its answer."""
	name: str
	url: str
	interval: float
	request: Dict[str, Any]
	text: bool
	history: bool
	fields: Dict[str, Field]

	@classmethod
	def read(cls, name: str, options: Any) -> Tuple['Source', list]:
		"""The source, and what was wrong with the keys that are left out of it."""
		if not isinstance(options, dict):
			raise ValueError(f'write a [sources.{name}] section')
		_known(options, _SOURCE_OPTIONS, name)
		url = options.get('url')
		if not isinstance(url, str) or not re.match(r'https?://[^/]', url):
			raise ValueError('it needs a url that starts with http:// or https://')
		if (answer := options.get('answer', 'json')) not in ('json', 'text'):
			raise ValueError(f'answer is "json" or "text", not {answer!r}')
		for table in ('headers', 'query', 'keys'):
			if not isinstance(options.get(table, {}), dict):
				raise ValueError(f'{table} must be a table')
		headers = {str(n): str(v) for n, v in options.get('headers', {}).items()}
		if 'bearer' in options:
			headers['Authorization'] = f'Bearer {options["bearer"]}'
		body = options.get('body')
		request = {
			'method': str(options.get('method', 'GET' if body is None else 'POST')),
			'headers': headers or None,
			'params': {n: str(v).lower() if isinstance(v, bool) else str(v) for n, v in options.get('query', {}).items()} or None,
			'body': body,
			'auth': (str(options['username']), str(options.get('password', ''))) if 'username' in options else None,
			'timeout': _number(options.get('timeout', 15), 'timeout'),
			'verifyTls': bool(options.get('verify-tls', True)),
		}
		fields, wrong = {}, []
		for key, said in options.get('keys', {}).items():
			try:
				fields[key] = Field.read(key, said, answer == 'text')
			except (TypeError, ValueError) as e:
				wrong.append(str(e))
		if not fields and not wrong:
			wrong.append('it has no keys; add a [sources.%s.keys] section' % name)
		interval = max(1.0, _number(options.get('interval', 300), 'interval'))
		return cls(name, url, interval, request, answer == 'text', bool(options.get('history', True)), fields), wrong


class JSON(SourcePlugin):
	"""The sources in the `[sources.NAME]` sections of its config, each asked every `interval` seconds."""

	__defaultConfig__ = '''
	[plugin]
	enabled = false
	'''

	#: Longer than the `timeout` of a request, so that the request's own error is the one that is logged.
	timeout = 120

	async def onStart(self) -> None:
		self.sources = self.readSources()
		self.declare({name.partition('#')[0]: f.key for source in self.sources for name, f in source.fields.items()})
		for source in self.sources:
			self.every(source.interval, partial(self.ask, source), source.name)

	def readSources(self) -> list:
		sources, units = [], {}
		for name, options in self.settingsTable('sources').items():
			if isinstance(options, dict) and options.get('enabled') is False:
				continue
			try:
				source, wrong = Source.read(name, options)
			except (TypeError, ValueError) as e:
				self.complain(name, f'the source {name!r} is left out: {e}')
				continue
			for n, line in enumerate(wrong):
				self.complain(f'{name} {n}', f'{name}: {line}')
			for key in list(source.fields):
				base, held = key.partition('#')[0], source.fields[key].key
				if any(key in other.fields for other in sources):
					self.complain(key, f'{name}: {key} comes from another source already, so it is left out here')
					del source.fields[key]
				elif units.setdefault(base, held).spec['sourceUnit'] != held.spec['sourceUnit']:
					self.complain(key, f'{name}: {key} must have the unit the other {base} keys have, {units[base].unit!r}')
					del source.fields[key]
			if source.fields:
				sources.append(source)
		if not sources:
			self.complain('sources', 'nothing to ask yet; add a [sources.NAME] section to its config')
		return sources

	async def ask(self, source: Source) -> Dict[str, Any]:
		if source.text:
			answer = await self.http.text(source.url, **source.request)
		else:
			answer = await self.http.json(source.url, record=source.name if source.history else False, **source.request)
		values = {}
		for name, wanted in source.fields.items():
			try:
				values[name] = wanted.value(answer)
			except Missing as e:
				self.complain(name, f'{source.name}: nothing at {wanted.path or wanted.pattern.pattern!r} for {name} (looking for {e})')
				values[name] = None
			except (TypeError, ValueError) as e:
				self.complain(name, f'{source.name}: {name}: {e}')
				values[name] = None
		return values


__plugin__ = JSON
