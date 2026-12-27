"""Add-ons: what is in the plugins folder, read before any of its code runs. Qt-free.

An add-on is a folder `<config>/plugins/<id>/` with a `plugin.toml` in it, the *manifest*. Its `kind` is its main job:

- `plugin`: talks to something and brings data in. Has an `entry`, the file with the code.
- `extension`: gives LevityDash a new ability (items, effects, displays). Read and listed, not loaded yet.
- `pack`: themes, dashboards, presets and icons. No code.

Any of them can also carry presets, themes, dashboards and icons. Those are used as soon as the add-on is on, with no
code run, so a frontend that shows a backend's data finds a plugin's presets without importing the plugin.

A loose `<config>/plugins/<name>.py` is an add-on too, a personal shortcut with the file name as its id.

Code runs with the rights of the person who started LevityDash; there is no sandbox. So an add-on with code is off until
its settings say `enabled = true`; a pack, which has none, is on unless they say `false`. The settings stay apart from the
manifest (`<id>/config.toml`, or `<name>.toml` beside a loose file), so an update of the add-on never touches them.

`PluginsLoader` (`lib/plugins/__init__.py`) runs the code; this module only finds, checks and answers questions.
Guide: `docs/plugins/authoring.md`.
"""
import logging
import re
import tomllib
from configparser import ConfigParser
from dataclasses import dataclass, field, fields
from importlib import metadata
from pathlib import Path
from threading import RLock
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from LevityDash.lib.configfile import parseIni, readToml

__all__ = [
	'API_VERSION', 'AddOn', 'KINDS', 'MANIFEST', 'Manifest', 'ManifestError', 'NEEDS', 'addOns', 'builtins', 'enabledFolders',
	'find', 'readManifest', 'recheck', 'refresh', 'setEnabled', 'withEnabled',
]

log = logging.getLogger('LevityDash.addons')

#: The plugin API this LevityDash has. It goes up only when a plugin written for the old one would break.
API_VERSION = 1

MANIFEST = 'plugin.toml'
KINDS = ('plugin', 'extension', 'pack')
#: What an add-on can say it needs (`Plugin.Requirement`). Shown to the person; only `packages` is checked.
NEEDS = ('display', 'network', 'internet', 'bluetooth', 'zigbee', 'z-wave', 'serial', 'sensor', 'platform-specific')
#: The folders an add-on can bring.
CONTENTS = ('presets', 'themes', 'dashboards', 'icons')
#: The new abilities an extension can add. Room for them, not built yet.
EXTENDS = ('items', 'effects', 'displays')

_ID = re.compile(r'[A-Za-z][A-Za-z0-9_-]*')
_BUILTIN = Path(__file__).resolve().parent / 'plugins' / 'builtin'


class ManifestError(ValueError):
	"""The manifest is wrong. The message is for the person who wrote it."""


@dataclass(frozen=True)
class Manifest:
	id: str
	kind: str = 'plugin'
	name: str = ''
	version: str = ''
	api: Optional[int] = None
	entry: Optional[str] = None
	description: str = ''
	author: str = ''
	license: str = ''
	homepage: str = ''
	needs: Tuple[str, ...] = ()
	packages: Tuple[str, ...] = ()
	keys: Tuple[str, ...] = ()
	presets: Optional[str] = None
	themes: Optional[str] = None
	dashboards: Optional[str] = None
	icons: Optional[str] = None
	extends: Mapping[str, Tuple[str, ...]] = field(default_factory=dict)

	@property
	def title(self) -> str:
		return self.name or self.id

	@property
	def adds(self) -> List[str]:
		"""The new abilities it lists (`items`, `effects`, `displays`)."""
		return [name for name in EXTENDS if self.extends.get(name)]


_TEXT = {f.name for f in fields(Manifest)} - {'api', 'needs', 'packages', 'keys', 'extends'}
_LISTS = {'needs', 'packages', 'keys'}


def _inside(folder: Path, relative: str, what: str) -> Path:
	"""`relative` in the add-on's own folder. A path that leaves it is refused."""
	path = (folder / relative).resolve()
	if not path.is_relative_to(folder.resolve()):
		raise ManifestError(f'{what} {relative!r} is outside the add-on\'s own folder')
	return path


def parseManifest(text: str) -> Manifest:
	"""The manifest in `text`. Raises `ManifestError` with everything that is wrong with it."""
	try:
		data = tomllib.loads(text)
	except tomllib.TOMLDecodeError as e:
		raise ManifestError(f'is not valid TOML: {e}') from None
	wrong = []
	if unknown := set(data) - _TEXT - _LISTS - {'api', 'extends'}:
		wrong.append(f'has unknown entries {", ".join(sorted(unknown))}')
	for name in _TEXT & set(data):
		if not isinstance(data[name], str) or not data[name].strip():
			wrong.append(f'{name} must be text')
	for name in _LISTS & set(data):
		if not isinstance(data[name], list) or not all(isinstance(i, str) for i in data[name]):
			wrong.append(f'{name} must be a list of texts')
	extends = data.get('extends', {})
	if not isinstance(extends, dict) or any(not isinstance(v, list) or not all(isinstance(i, str) for i in v) for v in extends.values()):
		wrong.append('[extends] holds lists of texts')
		extends = {}
	elif unknown := set(extends) - set(EXTENDS):
		wrong.append(f'[extends] has unknown entries {", ".join(sorted(unknown))}; it knows {", ".join(EXTENDS)}')
	if 'id' not in data:
		wrong.append('has no id')
	elif isinstance(data['id'], str) and not _ID.fullmatch(data['id']):
		wrong.append(f'id {data["id"]!r} may only hold letters, digits, - and _, and starts with a letter')
	kind = data.get('kind', 'plugin')
	if kind not in KINDS:
		wrong.append(f'kind must be one of {", ".join(KINDS)}, not {kind!r}')
	if kind == 'pack' and 'entry' in data:
		wrong.append('a pack has no code, so no entry; with code it is a plugin')
	if kind == 'plugin' and 'entry' not in data:
		wrong.append('has no entry, the file with the plugin\'s code')
	if 'entry' in data or kind != 'pack':
		if 'api' not in data:
			wrong.append(f'has no api, the plugin API version it is written for (now {API_VERSION})')
	if 'api' in data and (isinstance(data['api'], bool) or not isinstance(data['api'], int)):
		wrong.append('api must be a whole number')
	if isinstance(data.get('needs'), list) and (unknown := [i for i in data['needs'] if i not in NEEDS]):
		wrong.append(f'needs does not know {", ".join(map(str, unknown))}; it knows {", ".join(NEEDS)}')
	if wrong:
		raise ManifestError('; '.join(wrong))
	return Manifest(**{
		**{name: data[name] for name in _TEXT & set(data)},
		**{name: tuple(data[name]) for name in _LISTS & set(data)},
		'api': data.get('api'), 'extends': {name: tuple(value) for name, value in extends.items()},
	})


def readManifest(path: Path) -> Manifest:
	try:
		text = Path(path).read_text(encoding='utf-8')
	except (OSError, UnicodeDecodeError) as e:
		raise ManifestError(f'could not be read: {e}') from None
	return parseManifest(text)


def _missingPackages(packages: Iterable[str]) -> List[str]:
	"""What is not installed, or too old, one phrase each. Nothing is ever installed for the person."""
	try:
		from packaging.requirements import InvalidRequirement, Requirement
	except ImportError:  # only the name can be checked then
		Requirement = None
	missing = []
	for text in packages:
		if Requirement is None:
			name, wanted = re.split(r'[^A-Za-z0-9_.-]', text, maxsplit=1)[0], None
		else:
			try:
				parsed = Requirement(text)
			except InvalidRequirement:
				missing.append(f'{text!r} is not a package requirement')
				continue
			if parsed.marker is not None and not parsed.marker.evaluate():
				continue
			name, wanted = parsed.name, parsed.specifier
		try:
			have = metadata.version(name)
		except metadata.PackageNotFoundError:
			missing.append(f'needs the Python package {text}, which is not installed')
			continue
		if wanted is not None and not wanted.contains(have, prereleases=True):
			missing.append(f'needs the Python package {text}, and {have} is installed')
	return missing


@dataclass(eq=False)
class AddOn:
	"""One add-on as it stands: its manifest, where it is, whether it is on, and how loading it went.

	It answers to `name`, `running` and equality as a plugin does, so that a board which names a plugin that is not loaded
	here (`source: power-meter`) keeps that name and waits for it.
	"""
	id: str
	folder: Path
	manifest: Optional[Manifest] = None
	builtin: bool = False
	#: A loose `.py` file: no manifest, no folder of its own.
	loose: bool = False
	enabled: bool = False
	#: `off`, `on`, `loaded`, `failed` or `unsupported` (an extension: its contents are used, its code is not run).
	state: str = 'off'
	#: Why it is not loaded, in words for the person.
	message: str = ''
	#: Whether its presets, themes, dashboards and icons are used. They need no code, so they stay when the code failed:
	#: a board that uses one of its cards then shows it empty, not broken.
	contentsUsed: bool = False

	running = False

	@property
	def name(self) -> str:
		return self.id

	@property
	def title(self) -> str:
		return self.manifest.title if self.manifest is not None else self.id

	@property
	def entry(self) -> Optional[Path]:
		"""The file with its code, or None when it has none."""
		if self.manifest is None or self.manifest.entry is None:
			return None
		return self.folder / self.manifest.entry

	@property
	def hasCode(self) -> bool:
		return self.entry is not None

	@property
	def loads(self) -> bool:
		"""Whether its code is to be run."""
		return self.state == 'on' and self.hasCode

	@property
	def configPath(self) -> Path:
		"""Its settings file, whether it is there or not."""
		places = self._configPlaces()
		return next((p for p in places if p.is_file() and p.stat().st_size), places[0])

	def _configPlaces(self) -> List[Path]:
		if self.loose:
			return [self.folder / f'{self.id}.toml', self.folder / f'{self.id}.ini']
		return [self.folder / 'config.toml', self.folder / 'config.ini']

	def contents(self, what: str) -> Optional[Path]:
		"""The folder with its `presets`, `themes`, `dashboards` or `icons`, or None."""
		name = getattr(self.manifest, what, None) if self.manifest is not None else None
		return self.folder / name if name else None

	def fail(self, message: str) -> None:
		self.state, self.message = 'failed', message

	def __eq__(self, other) -> bool:
		return getattr(other, 'name', other) == self.id

	def __hash__(self) -> int:
		return hash(self.id)

	def __str__(self) -> str:
		return self.id


# --------------------------------------------------------------------------- settings: on or off

def _readEnabled(path: Path) -> Optional[bool]:
	"""What a settings file says about `enabled`, or None when it says nothing. Raises `ValueError` for a broken file."""
	if not path.is_file() or not path.stat().st_size:
		return None
	sections = (readToml(path) if path.suffix == '.toml' else parseIni(path))
	value = str(sections.get('plugin', {}).get('enabled') or '').strip().lower()
	return ConfigParser.BOOLEAN_STATES.get(value)


def withEnabled(text: str, enabled: bool) -> str:
	"""Settings `text` with `enabled` set under `[plugin]`. Everything else, comments included, stays as written."""
	line = f'enabled = {"true" if enabled else "false"}'
	lines = text.splitlines()
	section = next((i for i, l in enumerate(lines) if re.fullmatch(r'\s*\[\s*plugin\s*\]\s*(#.*)?', l)), None)
	if section is None:
		return '\n'.join(['[plugin]', line, '', *lines]).rstrip('\n') + '\n'
	for i in range(section + 1, len(lines)):
		if re.match(r'\s*\[', lines[i]):
			break
		if found := re.match(r'(\s*)enabled\s*=\s*(?:"[^"]*"|\'[^\']*\'|[^#]*?)(\s*#.*)?$', lines[i]):
			lines[i] = f'{found[1]}{line}{found[2] or ""}'
			return '\n'.join(lines) + '\n'
	lines.insert(section + 1, line)
	return '\n'.join(lines) + '\n'


def setEnabled(addon: AddOn, enabled: bool, default: str = '') -> Path:
	"""Write the choice into the add-on's settings file and return its path. `default` is the text a new file starts from."""
	path = addon.configPath
	text = path.read_text(encoding='utf-8') if path.is_file() and path.stat().st_size else default
	path.parent.mkdir(parents=True, exist_ok=True)
	path.write_text(withEnabled(text, enabled), encoding='utf-8')
	addon.enabled = enabled
	return path


# --------------------------------------------------------------------------- finding them

_lock = RLock()
_found: Optional[Dict[str, AddOn]] = None
_foundIn: Optional[Path] = None


def pluginsFolder() -> Path:
	# Looked up on each use, not at import: the config folder is decided after this module loads.
	from LevityDash import LevityDashboard
	return Path(str(LevityDashboard.paths.config)) / 'plugins'


def builtins() -> Dict[str, AddOn]:
	"""The plugins LevityDash ships, by id. Trusted code: the loader builds each one, on or off, so that a board can read
	the titles and units of its keys; `enabled` decides only whether it starts."""
	found = {}
	for path in sorted([*_BUILTIN.glob('*.plugin.toml'), *_BUILTIN.glob(f'*/{MANIFEST}')], key=lambda p: str(p.relative_to(_BUILTIN))):
		manifest = readManifest(path)
		found[manifest.id] = AddOn(manifest.id, path.parent, manifest, builtin=True, enabled=True, state='on')
	return dict(sorted(found.items()))


def _check(addon: AddOn) -> None:
	"""Decide the state of an add-on from its manifest and settings. Nothing of it runs here."""
	manifest = addon.manifest
	# In the order a person would fix them: wrong folder, wrong version, not switched on, something missing.
	if not addon.loose and addon.folder.name != manifest.id:
		return addon.fail(f'its folder is called {addon.folder.name!r} and its id is {manifest.id!r}: rename the folder to {manifest.id}')
	if manifest.api is not None and manifest.api != API_VERSION:
		newer = manifest.api > API_VERSION
		return addon.fail(f'it is written for plugin API {manifest.api} and this LevityDash has {API_VERSION}: '
			+ ('update LevityDash' if newer else 'it needs a newer version of the add-on'))
	try:
		said = _readEnabled(addon.configPath)
	except (ValueError, OSError) as e:
		return addon.fail(f'its settings {addon.configPath.name} could not be read: {e}')
	addon.enabled = said if said is not None else not addon.hasCode
	if not addon.enabled:
		where = addon.configPath.relative_to(pluginsFolder().parent)
		addon.state, addon.message = 'off', f'set enabled = true under [plugin] in {where}, or turn it on in the Plugins menu'
		return
	try:
		for what in CONTENTS:
			if (folder := getattr(manifest, what)) and not _inside(addon.folder, folder, what).is_dir():
				raise ManifestError(f'{what} names the folder {folder!r}, which is not there')
		if manifest.entry is not None and not _inside(addon.folder, manifest.entry, 'entry').is_file():
			raise ManifestError(f'entry names the file {manifest.entry!r}, which is not there')
	except ManifestError as e:
		return addon.fail(str(e))
	addon.contentsUsed = True
	if missing := _missingPackages(manifest.packages):
		return addon.fail('; '.join(missing))
	addon.state, addon.message = 'on', ''
	if manifest.kind == 'extension':
		addon.state = 'unsupported'
	if manifest.adds or manifest.kind == 'extension':
		addon.message = f'adding {" and ".join(manifest.adds) or "new abilities"} is not supported yet'


def recheck(addon: AddOn) -> None:
	"""Read its settings and look at what it needs again, after it was turned on."""
	if addon.manifest is not None:
		addon.contentsUsed = False
		_check(addon)


def _scan(root: Path) -> Dict[str, AddOn]:
	found: Dict[str, AddOn] = {}
	taken = {id_.casefold(): 'a built-in plugin' for id_ in builtins()}
	if not root.is_dir():
		return found
	# Folders first, so a loose file never hides one.
	entries = sorted((p for p in root.iterdir() if not p.name.startswith(('.', '_'))), key=lambda p: (p.is_file(), p.name.casefold()))
	for path in entries:
		if path.is_dir():
			if not (path / MANIFEST).is_file():
				if any(path.glob('*.py')):
					log.warning(f'plugins/{path.name} has code but no {MANIFEST}, so it is not used')
				continue
			addon = AddOn(path.name, path)
			try:
				addon.manifest = readManifest(path / MANIFEST)
			except ManifestError as e:
				addon.fail(f'{MANIFEST} {e}')
		elif path.suffix == '.py':
			addon = AddOn(path.stem, root, Manifest(path.stem, entry=path.name), loose=True)
			if not _ID.fullmatch(path.stem):
				addon.fail('a plugin file\'s name may only hold letters, digits, - and _, and starts with a letter')
		else:
			continue
		if addon.state != 'failed':
			try:
				_check(addon)
			except Exception as e:  # noqa: BLE001 - one add-on never stops the others
				addon.fail(f'it could not be checked: {e!r}')
		if (owner := taken.get(addon.id.casefold())) is not None:
			addon.fail(f'{owner} already has the name {addon.id}')
			addon.contentsUsed, addon.id = False, f'{addon.id} (plugins/{path.name})'
		found[addon.id] = addon
		taken.setdefault(addon.id.casefold(), f'plugins/{path.name}')
	return found


def refresh() -> Dict[str, AddOn]:
	"""Read the plugins folder again. States of add-ons already loaded are lost, so the loader calls this once."""
	global _found, _foundIn
	with _lock:
		_foundIn = pluginsFolder()
		_found = _scan(_foundIn)
		return _found


def addOns() -> Dict[str, AddOn]:
	"""The person's own add-ons by id, read once (`refresh` reads them again)."""
	with _lock:
		if _found is None or _foundIn != pluginsFolder():
			return refresh()
		return _found


def find(name: Any) -> Optional[AddOn]:
	return addOns().get(name) if isinstance(name, str) else None


def enabledFolders(what: str) -> List[Tuple[str, Path]]:
	"""`(id, folder)` of the `presets`, `themes`, `dashboards` or `icons` that the add-ons which are on bring."""
	return [(addon.id, folder) for addon in addOns().values() if addon.contentsUsed and (folder := addon.contents(what)) is not None]
