import re
import sys
from dataclasses import dataclass, field
from importlib import import_module
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType
from typing import Any, ClassVar, Dict, Hashable, Iterator, List, Optional, Type

from LevityDash import LevityDashboard
from LevityDash.lib import addons
from LevityDash.lib.addons import AddOn
from LevityDash.lib.config import pluginConfig
from LevityDash.lib.log import LevityPluginLog as pluginLog
from LevityDash.lib.plugins import categories, errors, history, observation, schema
from LevityDash.lib.plugins.utils import Request, GuardedRequest
from LevityDash.lib.plugins.observation import Container
from LevityDash.lib.plugins.plugin import AnySource, Plugin, SomePlugin
from LevityDash.lib.plugins.dispatcher import PluginValueDirectory
from LevityDash.lib.utils import PluginPool, PluginThread, UnsetKwarg, classproperty

Plugins: 'PluginsLoader'

@dataclass
class PluginData:
	name: str = field(hash=True)
	instance: Plugin = field(repr=False)
	thread: PluginThread = field(default=None, hash=False, repr=False, init=False)
	requires: Optional[Dict[str, Any]] = field(default_factory=dict, hash=False, repr=False)

	def __post_init__(self):
		self.thread = self.instance.thread


class GlobalSingleton(type):
	instances: ClassVar[Dict[str, Any]] = {}
	__root: ClassVar[ModuleType]

	def __new__(mcs, clsName, bases, attrs, **kwargs):
		name = kwargs.get('name', None) or clsName
		if name not in mcs.instances:
			instance = super().__new__(mcs, name, bases, attrs)()
			if (root := mcs.root) is not None:
				root.__setattr__(name, instance)
			setattr(LevityDashboard, name, instance)
			mcs.instances[name] = instance
		return mcs.instances[name]

	@classproperty
	def root(mcs):
		try:
			return mcs.__root
		except AttributeError:
			try:
				import LevityDash as root
				mcs.__root = root
				root.singletons = mcs
				return mcs.__root
			except ImportError:
				return None


class PluginsLoader(metaclass=GlobalSingleton, name='plugins'):
	instance: ClassVar['Plugins'] = None
	network_available: bool
	# network_manager = QNetworkConfigurationManager()
	# network_changed = network_manager.onlineStateChanged
	plugins_thread_pool: ClassVar[PluginPool] = PluginPool()

	_plugin_workers: ClassVar[Dict[Plugin, PluginThread]] = {}

	__plugin_instances: Dict[str, Plugin] = {}

	def __init__(self):
		self.dispatcher = PluginValueDirectory(self)

	def load_all(self):
		"""Load the plugins LevityDash ships, then the person's own add-ons (`lib/addons.py` finds and checks those)."""
		if LevityDashboard.isBuilding:
			return
		for addon in addons.builtins().values():
			self.load(addon)
		for addon in addons.refresh().values():
			self.load(addon)
		pluginLog.info(f'Loaded {len(self.__plugin_instances)} plugins')

	@property
	def addOns(self) -> Dict[str, AddOn]:
		"""The person's own add-ons by id, loaded or not."""
		return addons.addOns()

	def load(self, addon: AddOn) -> List[Plugin]:
		"""Run an add-on's code and connect what it brings. Whatever goes wrong stays with this add-on: one line in the
		log, and `state` and `message` on the add-on for the Plugins menu."""
		if not self._mayLoad(addon):
			return []
		loaded = []
		try:
			plugin_ = self._pluginClass(addon)
			for pluginInstance in self._instantiate(addon.id, plugin_):
				if pluginInstance.name in self.__plugin_instances:
					raise errors.PluginError(f'there is already a plugin called {pluginInstance.name!r}')
				pluginInstance.manager = self
				self.dispatcher.connect_plugin(pluginInstance)
				self.__plugin_instances[pluginInstance.name] = pluginInstance
				loaded.append(pluginInstance)
				statusColor = 'green' if pluginInstance.enabled else 'red'
				pluginLog.info(f'Loaded plugin [{statusColor}]{pluginInstance.name}[/{statusColor}]')
		except errors.PluginDisabled:
			pluginLog.info(f'Plugin {addon.id} is disabled')
			addon.state, addon.message = 'off', 'it is turned off in its own code (__disabled__)'
		except (Exception, SystemExit) as e:  # an add-on that calls sys.exit() must not take the dashboard with it
			said = f'{e}' if isinstance(e, errors.PluginError) else f'{type(e).__name__}: {e}'
			addon.fail(said)
			pluginLog.error(f'Plugin {addon.id} could not be loaded: {said}')
			pluginLog.debug(f'Plugin {addon.id}', exc_info=e)
		else:
			addon.state = 'loaded'
		return loaded

	def _mayLoad(self, addon: AddOn) -> bool:
		"""Whether this process runs the add-on's code; says why not, once, when it does not."""
		if addon.builtin:
			return addon.id not in self.__plugin_instances
		if addon.state == 'failed':
			pluginLog.error(f'Add-on {addon.id} is not used: {addon.message}')
		elif addon.state == 'off':
			pluginLog.info(f'Add-on {addon.id} is off: {addon.message}')
		elif addon.message:
			pluginLog.warning(f'Add-on {addon.id}: {addon.message}')
		if not addon.loads:
			return False
		if self.dispatcher.backend_mode == 'remote':
			# The backend runs it. Its presets and themes are used here all the same.
			addon.message = 'its code runs in the backend, which has to be restarted after it is turned on'
			return False
		return True

	def enable(self, id_: str) -> AddOn:
		"""Turn a person's add-on on: write it in its settings, and here and now run and start it."""
		addon = self.addOns[id_]
		addon.enabled, default = True, ''
		if addon.hasCode and self.dispatcher.backend_mode != 'remote' and not addon.configPath.is_file():
			# A first start writes the settings the plugin has, so there is something to fill in.
			try:
				default = getattr(self._pluginClass(addon), '__defaultConfig__', '')
			except (Exception, SystemExit) as e:
				addon.fail(f'{type(e).__name__}: {e}')
				pluginLog.error(f'Plugin {addon.id} could not be loaded: {addon.message}')
				return addon
		addons.setEnabled(addon, True, default if isinstance(default, str) else '')
		if here := [p for p in self if type(p).addOn is addon]:  # turned off and on again: its code is still loaded
			for plugin_ in here:
				if not plugin_.running:
					plugin_.start()
			addon.message = ''
			return addon
		addons.recheck(addon)
		for plugin_ in self.load(addon):
			history.restoreLog(plugin_)
			plugin_.thread.start()
		return addon

	def disable(self, id_: str) -> AddOn:
		"""Turn a person's add-on off: write it in its settings and stop it. Its code leaves with the next start."""
		addon = self.addOns[id_]
		addons.setEnabled(addon, False)
		for plugin_ in self:
			if type(plugin_).addOn is addon and plugin_.running:
				plugin_.stop()
		if addon.state != 'loaded':
			addons.recheck(addon)
		return addon

	@staticmethod
	def _instantiate(name: str, plugin_: Type[Plugin]) -> List[Plugin]:
		"""Build the instances a plugin module contributes.

		Normally one, keyed by its own ``name``. A plugin class may instead
		declare ``__instances__``, a classmethod returning an iterable of
		already-constructed instances - the hook that lets one module cover
		several physical devices (Govee's per-thermometer instances) without
		every consumer learning about devices.

		The mechanism is general; the policy - what a device is, how it is
		configured, what the instances are called - stays with the plugin.
		Instances must have distinct ``name`` values, since ``name`` is the
		key for the dispatcher, the wire protocol, and ``source:`` in saved
		dashboards.
		"""
		factory = getattr(plugin_, '__instances__', None)
		if factory is None:
			return [plugin_()]

		instances = list(factory())
		if not instances:
			pluginLog.info(f'{name}: no instances configured')
			return []

		seen = {}
		for instance in instances:
			if (existing := seen.get(instance.name)) is not None:
				pluginLog.error(
					f'{name}: two instances both named {instance.name!r}; keeping the first. '
					f'Names must be unique - they key the dispatcher and saved dashboards.'
				)
				continue
			seen[instance.name] = instance
		return list(seen.values())

	def start(self):
		pluginLog.info(' Starting Plugins '.center(80, '-'))
		plugin_threads = [i for i in self if i.enabled]

		# Before any plugin runs, so its first live reading lands after the saved history.
		for plugin_ in plugin_threads:
			history.restoreLog(plugin_)
		for plugin_ in plugin_threads:
			plugin_.thread.start()
		history.startRecorder(self)
		pluginLog.info(' Thread Pool Started '.center(80, '-'))

	def stop(self):
		pluginLog.info('--------------------- Stopping plugins ---------------------')
		for plugin in self:
			try:
				if plugin.running:
					plugin.stop()
			except Exception as e:
				pluginLog.error(f'Error stopping plugin {plugin.name}: {e}')

	# @property
	# def network_available(self) -> bool:
	# 	return PluginsLoader.network_manager.isOnline()

	# def on_network_availility_change(self, available: bool):
	# 	if available and pluginConfig['Options'].getboolean('enabled') and self.network_available is None:
	# 		asyncio.gather(*(plugin_.asyncStart() for plugin_ in self if plugin_.enabled))
	# 	print(f'plugins Network availability changed to {available}')

	def _pluginClass(self, addon: AddOn) -> Type[Plugin]:
		"""Import the add-on's code and return its plugin class."""
		if addon.builtin:
			module = import_module(f'LevityDash.lib.plugins.builtin.{addon.id}')
		else:
			module = self._importFile(addon)
		if hasattr(module, '__disabled__'):
			raise errors.PluginDisabled(f'Plugin {addon.id} is disabled')
		if (plugin_ := getattr(module, '__plugin__', None)) is None:
			raise errors.MissingPluginDeclaration('it has no `__plugin__ = <the plugin class>` line')
		if not addon.builtin:
			if not (isinstance(plugin_, type) and issubclass(plugin_, Plugin)):
				raise errors.PluginError(f'__plugin__ is {plugin_!r}, not a plugin class')
			plugin_.addOn = addon
		return plugin_

	@staticmethod
	def _importFile(addon: AddOn) -> ModuleType:
		"""Import the add-on's entry file under a name of its own. `sys.path` stays as it is: files beside the entry are
		imported as `from . import other`."""
		name = f'levitydash_addon_{re.sub(r"[^A-Za-z0-9_]", "_", addon.id)}'
		if (known := sys.modules.get(name)) is not None and getattr(known, '__addon__', None) is addon:
			return known
		for old in [i for i in sys.modules if i == name or i.startswith(f'{name}.')]:
			del sys.modules[old]
		# A loose file has no folder of its own, so nothing beside it can be imported relative to it.
		spec = spec_from_file_location(name, addon.entry, submodule_search_locations=None if addon.loose else [str(addon.entry.parent)])
		module = module_from_spec(spec)
		module.__addon__ = addon
		sys.modules[name] = module
		try:
			spec.loader.exec_module(module)
		except BaseException:
			sys.modules.pop(name, None)
			raise
		return module

	def __getitem__(self, item: str) -> Plugin:
		return self.__plugin_instances[item]

	def get(self, item: Hashable | str, default: Any = UnsetKwarg) -> Plugin:
		if item == 'any' or item is AnySource or item is SomePlugin:
			return AnySource
		if (plugin := self.__plugin_instances.get(item)) is not None:
			return plugin
		# An add-on that is off, or runs in the backend: a board that names it keeps the name and waits for it.
		if (addon := addons.find(item)) is not None and addon.hasCode:
			return addon
		return None if default is UnsetKwarg else default

	def __iter__(self) -> Iterator[Plugin]:
		return iter(self.__plugin_instances.values())

	def __len__(self) -> int:
		return len(self.__plugin_instances)

	def __contains__(self, item: str) -> bool:
		return item in self.__plugin_instances or item == 'any' or item is SomePlugin

	def __getattr__(self, item: str) -> Plugin:
		if item in self.__plugin_instances:
			return self.__plugin_instances[item]
		return super().__getattribute__(item)

	def __dir__(self) -> Iterator[str]:
		return iter(self.__plugin_instances.keys())

	@property
	def plugins(self) -> Dict[str, Plugin]:
		return self.__plugin_instances

	@property
	def enabled_plugins(self):
		return {p for p in self.__plugin_instances.values() if p.enabled}
