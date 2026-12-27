"""Variables in a `.levity` file: `vars:` at the root, `$name` wherever a value goes.

```yaml
vars:
  hot: 90°F
  temp: environment.temperature.temperature
  gap: 3mm
items:
  - type: stack
    padding: $gap
    items:
      - type: text
        text: Hot
        when: $temp > $hot        # spliced as text: environment.temperature.temperature > 90°F
        geometry: {height: $tall} # a whole value keeps its type, so a number stays a number
```

- A value that is exactly `$name` (or `${name}`) becomes the variable, with its own type.
- `$name` or `${name}` inside longer text is spliced in as text. Use the braces when a letter,
  digit or hyphen follows (`${room}-1`).
- A variable may use the ones defined before it.
- A mapping key may be a variable too (`$temp: {plot: …}`) when the variable is text.
- A name that is not a variable is left as written, so theme tokens (`$accent`) go on to the
  theme engine, which reports the ones it does not know.
- A save writes the `$name` back. `retemplate` takes what the app would save now, what the file
  resolved to when it loaded, and the file as written: wherever the live value still equals the
  resolved one, it writes the template's text; wherever it differs (the user edited it, or the app
  normalised it) it writes the live value.
- A `vars.yaml` beside `config.toml` holds variables for every dashboard. The file's own `vars:` is read after it,
  so a name defined in both takes the file's value, and a file variable may use a shared one.
- Nothing here raises: a bad `vars:` is logged and the file loads without it.

Qt-free and import-free, so a tool can resolve a file without booting the app.
"""
import logging
import re
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict

__all__ = ["VARIABLES_FILE", "loadSharedVariables", "resolveVariables", "retemplate", "substitute", "variableDefinitions"]

log = logging.getLogger("LevityDash.variables")

VARIABLES_FILE = 'vars.yaml'

_REFERENCE = re.compile(r'\$(?:\{([A-Za-z_][\w-]*)\}|([A-Za-z_]\w*))')
_WHOLE = re.compile(r'^\s*\$(?:\{([A-Za-z_][\w-]*)\}|([A-Za-z_]\w*))\s*$')


def substitute(value: Any, variables: Dict[str, Any]) -> Any:
	"""`value` with every `$name` that names a variable replaced. Containers are copied, not changed."""
	if isinstance(value, str):
		if (whole := _WHOLE.match(value)) and (name := whole.group(1) or whole.group(2)) in variables:
			# A copy: a mapping such as `$card` stands in many items, and each loader takes its own keys out of it.
			return deepcopy(variables[name])

		def splice(match: re.Match) -> str:
			name = match.group(1) or match.group(2)
			return str(variables[name]) if name in variables else match.group(0)

		return _REFERENCE.sub(splice, value) if '$' in value else value
	if isinstance(value, dict):
		return {_key(key, variables): substitute(item, variables) for key, item in value.items()}
	if isinstance(value, list):
		return [substitute(item, variables) for item in value]
	return value


def _key(key: Any, variables: Dict[str, Any]) -> Any:
	"""A mapping key with its `$name` replaced, when that gives text (a preset's `$key: {...}` is a series named by a variable)."""
	if isinstance(key, str) and '$' in key:
		resolved = substitute(key, variables)
		return resolved if isinstance(resolved, str) else key
	return key


def _definitions(raw: Any, shared: Dict[str, Any] | None = None) -> Dict[str, Any]:
	"""`raw` (a `vars:` mapping) resolved in order. `shared` names are available to it and lose to a name `raw` defines."""
	if not isinstance(raw, dict):
		log.error(f'vars must be a mapping of names to values, not {raw!r}; the file loads without variables')
		return dict(shared or {})
	variables: Dict[str, Any] = dict(shared or {})
	for name, value in raw.items():
		if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z_][\w-]*', name):
			log.error(f'variable name {name!r} is not a plain name; it is skipped')
			continue
		variables[name] = substitute(value, variables)
	return variables


def variableDefinitions(state: Any, shared: Dict[str, Any] | None = None) -> Dict[str, Any]:
	"""Every variable `state` can use: the shared ones, then its own `vars:`."""
	raw = state.get('vars') if isinstance(state, dict) else state
	if raw is None:
		return dict(shared or {})
	return _definitions(raw, shared)


def loadSharedVariables(path: Path | str | None) -> Dict[str, Any]:
	"""The variables in the `vars.yaml` at `path` (a file, or the folder that holds it). Empty when there is none; a bad file is logged."""
	try:
		if path is None:
			return {}
		# The config's `userPath` is an `EasyPath`, which wraps a `Path` rather than being one.
		path = Path(getattr(path, 'path', path))
		if path.is_dir():
			path = path / VARIABLES_FILE
		if not path.is_file():
			return {}
		import yaml
		raw = yaml.safe_load(path.read_text(encoding='utf-8'))
		if raw is None:
			return {}
		# A file may put the names at the top level or under `vars:`.
		if isinstance(raw, dict) and set(raw) == {'vars'}:
			raw = raw['vars']
		return _definitions(raw)
	except Exception:
		log.exception(f'{path} could not be read; the dashboards load without shared variables')
		return {}


def resolveVariables(state: Any, shared: Dict[str, Any] | None = None) -> Any:
	"""The root of a dashboard with its `vars:` (and the `shared` ones) applied to everything else. The `vars:` block stays, so a save keeps the definitions."""
	if not isinstance(state, dict) or ('vars' not in state and not shared):
		return state
	try:
		variables = variableDefinitions(state, shared)
		if not variables:
			return state
		return {key: (item if key == 'vars' else substitute(item, variables)) for key, item in state.items()}
	except Exception:
		log.exception('variables could not be applied; the file loads as written')
		return state


def _names(items: list) -> Any:
	"""The `name` of every dict in `items` when each has one and they are all different, else None."""
	if not all(isinstance(item, dict) and isinstance(item.get('name'), str) for item in items):
		return None
	names = [item['name'] for item in items]
	return names if len(set(names)) == len(names) else None


_LEADING_NUMBER = re.compile(r'^\s*([-+]?\d+(?:\.\d+)?)\s*[°º˚]?\s*$')


def _same(live: Any, resolved: Any) -> bool:
	"""Equal, or the same number once the app has added a degree sign (`30°` for `30`)."""
	if live == resolved:
		return True
	if isinstance(live, str) and isinstance(resolved, (int, float)) and not isinstance(resolved, bool):
		found = _LEADING_NUMBER.match(live)
		return found is not None and float(found.group(1)) == float(resolved)
	return False


def _kind(item: dict) -> tuple:
	return tuple(repr(item.get(k)) for k in ('type', 'name', 'key', 'text', 'preset'))


def _place(item: dict) -> list:
	"""The numbers of an item's geometry, to tell two of a kind apart."""
	geometry = item.get('geometry')
	values = geometry.values() if isinstance(geometry, dict) else ()
	found = (re.match(r'\s*([-+]?\d+(?:\.\d+)?)', str(v)) for v in values)
	return [float(m.group(1)) for m in found if m]


def _pairs(live: list, resolved: list) -> Any:
	"""For each item of `live` the index of the same item in `resolved`, when the app wrote them in another order.

	Items are told apart by what they are (type, name, key, text), and two alike by where they stand. None when the
	lists are not mappings of the same kinds, so the caller goes by position.
	"""
	if not all(isinstance(item, dict) for item in (*live, *resolved)) or len(live) != len(resolved):
		return None
	if sorted(map(_kind, live)) != sorted(map(_kind, resolved)):
		return None
	free = list(range(len(resolved)))
	found = []
	for item in live:
		alike = [i for i in free if _kind(resolved[i]) == _kind(item)]
		here = _place(item)
		# the order written wins a tie (`min` keeps the first)
		index = min(alike, key=lambda i: sum(abs(a - b) for a, b in zip(here, _place(resolved[i]))))
		free.remove(index)
		found.append(index)
	return found


def retemplate(live: Any, resolved: Any, template: Any, collapse: Any = None) -> Any:
	"""`live` with the `$name` text of `template` restored wherever `live` still equals `resolved`.

	`resolved` is `template` after `resolveVariables`, so the two have the same shape. A list lines up by
	`name` when every item has a distinct one, else by position, and only when the lengths agree.
	`collapse(live, template, resolved)` is offered each mapping `live` meets that `template` wrote as a preset use
	(`lib/presets.py`); it returns the short form to save, or None to go on as usual.
	"""
	try:
		if _same(live, resolved):
			return template
		if collapse is not None and isinstance(template, dict) and 'preset' in template and (short := collapse(live, template, resolved)) is not None:
			return short
		if isinstance(live, dict) and isinstance(resolved, dict) and isinstance(template, dict):
			# `resolved` is built from `template` in order, so the two line up by position even where a `$name` key was replaced.
			written = dict(zip(resolved, template)) if len(resolved) == len(template) else {}
			return {
				written.get(key, key): retemplate(value, resolved[key], template[written.get(key, key)], collapse) if key in resolved and written.get(key, key) in template else value
				for key, value in live.items()
			}
		if isinstance(live, list) and isinstance(resolved, list) and isinstance(template, list) and len(resolved) == len(template):
			liveNames, resolvedNames = _names(live), _names(resolved)
			if liveNames is not None and resolvedNames is not None:
				where = {name: index for index, name in enumerate(resolvedNames)}
				# An item whose name changed has no match. When as many names went as are new, they pair up in order.
				gone = [index for index, name in enumerate(resolvedNames) if name not in liveNames]
				new = [index for index, name in enumerate(liveNames) if name not in where]
				pair = dict(zip(new, gone)) if len(gone) == len(new) else {}
				return [
					retemplate(item, resolved[index], template[index], collapse) if (index := where.get(name, pair.get(position))) is not None else item
					for position, (name, item) in enumerate(zip(liveNames, live))
				]
			if (order := _pairs(live, resolved)) is not None:
				return [retemplate(item, resolved[i], template[i], collapse) for item, i in zip(live, order)]
			if len(live) == len(resolved):
				return [retemplate(*triple, collapse) for triple in zip(live, resolved, template)]
	except Exception:
		log.exception('a save could not restore the variable names; it writes the values')
	return live
