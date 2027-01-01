import argparse
import asyncio
import logging
import os
import shutil
import webbrowser
from collections import deque
from configparser import NoOptionError, SectionProxy
from datetime import datetime, timedelta
from logging.handlers import QueueHandler, QueueListener, RotatingFileHandler
from pathlib import Path
from typing import ClassVar, Dict, List

from dotty_dict import Dotty as Dotty_
from PySide6.QtWidgets import QApplication, QStatusBar
from rich.console import Console
from rich.logging import RichHandler
from rich.style import Style
from rich.text import Text as RichText
from rich.theme import Theme
from sys import gettrace

from . import LevityDashboard as lvdash

suppressedModules = [asyncio]

class Dotty(Dotty_):

	# def __init__(self, dictionary = None, separator='.', esc_char='\\', no_list=False):
	# 	dictionary = self._recursive_to_dotty(dictionary or {})
	# 	super().__init__(dictionary, separator, esc_char, no_list)
	#
	# def _recursive_to_dotty(self, value: dict) -> dict:
	# 	for k, v in value.items():
	# 		if isinstance(v, dict):
	# 			value[k] = Dotty(v)
	# 	return value

	def __getattr__(self, item):
		return self[item]


try:
	import bleak
	suppressedModules.append(bleak)
except ImportError:
	pass

logging_levels = logging._nameToLevel

def install_sentry():
	try:
		endpoint = lvdash.config.get('Logging', 'sentry_endpoint')
		if endpoint:
			import sentry_sdk
			sentry_sdk.init(
				dsn=endpoint,
				traces_sample_rate=1.0
			)
	except ImportError:
		logging.warning("Sentry SDK not installed. Install with `pip install sentry-sdk` or `pip install LevityDash[monitoring]`")
	except AttributeError:
		pass
	except NoOptionError:
		try:
			import sentry_sdk
			print(f"Sentry is installed but Logging.sentry_endpoint not set in config")
		except ImportError:
			pass


def install_log_tail(handlers_: List[logging.Handler], level: int = logging.DEBUG):
	try:
		token = os.environ.get("LOGTAIL_SOURCE_TOKEN", None) or lvdash.config.get('Logging', 'logtail_token')
		if token:
			from logtail import LogtailHandler
			handlers_.append(LogtailHandler(source_token=token, level=level, include_extra_attributes=True))
	except ImportError:
		logging.warning("Logtail not installed. Install with `pip install logtail-python` or `pip install LevityDash[monitoring]`")
	except NoOptionError:
		try:
			import logtail
			print(f"Logtail is installed but no token was found. Set Logging.logtail_token in config or set LOGTAIL_SOURCE_TOKEN environment variable")
		except ImportError:
			pass


def levelFilter(level: int):
	def filter(record):
		return record.levelno >= level

	return filter


class StatusBarHandler(logging.Handler):

	def emit(self, record):
		if record.levelno < 1:
			return
		try:
			if (bar := self.statusBar) is not None:
				bar.showMessage(f'{datetime.fromtimestamp(int(record.created)):%X} | {record.getMessage()}')
		except Exception:
			pass

	@property
	def statusBar(self) -> QStatusBar | None:
		# The focused window's bar, else nothing: `activeWindow()` is None with no focus (a fresh launch, or
		# a click on another app), and asking it for a status bar raised inside the log handler.
		if (bar := getattr(lvdash, 'status_bar', None)) is not None:
			return bar
		window = QApplication.instance().activeWindow()
		return window.statusBar() if window is not None else None



class LevityHandler(RichHandler):
	__level = 0

	def get_level_text(self, record: logging.LogRecord) -> RichText:
		"""Get the level name from the record.

		Args:
				record (LogRecord): LogRecord instance.

		Returns:
				Text: A tuple of the style and level name.
		"""
		level_name = record.levelname
		level_text = RichText.styled(
			level_name.ljust(9), f"logging.level.{level_name.lower()}"
		)
		return level_text

	@property
	def level(self):
		return self.__level

	@level.setter
	def level(self, value):
		self.__level = value


class RichRotatingLogHandlerProxy(RotatingFileHandler, LevityHandler):
	"""
	RichRotatingLogHandler is a subclass of RotatingFileHandler that uses Rich's Log Handler and Console to format the record.
	"""

	def __init__(self, *args, **kwargs):
		RotatingFileHandler.__init__(self, **{kwarg: value for kwarg, value in kwargs.items() if kwarg in RotatingFileHandler.__init__.__code__.co_varnames})
		RichHandler.__init__(self, **{kwarg: value for kwarg, value in kwargs.items() if kwarg in RichHandler.__init__.__annotations__})
		self.console.file = self.stream
		self._log_render.level_width = 10

	def emit(self, record: logging.LogRecord):
		try:
			if self.shouldRollover(record):
				self.doRollover()
			# Resynced unconditionally, not only on a successful rollover: two
			# processes sharing one log path (e.g. frontend + backend, both
			# logging to the same LevityDash.log) can race a rollover's
			# rename/reopen, closing self.stream out from under this handler.
			# console.file was left stale-and-closed in that case, and since
			# it's only ever reassigned here, every subsequent emit() failed
			# with "I/O operation on closed file" until the log happened to
			# grow enough to trigger (and this time win) another rollover -
			# reproduced directly by forcing a failed rollover mid-emit.
			self.console.file = self.stream
			RichHandler.emit(self, record)
		except Exception as e:
			RichHandler.handleError(self, record)


class _KeepRecordQueueHandler(QueueHandler):
	"""Hands each record to the log file's thread whole. The stock `QueueHandler.prepare` formats the message and drops `exc_info`, which
	would cost the file its rich tracebacks."""

	def prepare(self, record):
		return record


def drainLog() -> None:
	"""Writes everything still queued for the log file and the console. Called at exit, and before any `os._exit`, which skips `atexit`."""
	for name in ('fileListener', 'consoleListener'):
		listener = _LevityLogger.__dict__.get(name)
		if listener is not None:
			try:
				listener.stop()
			except Exception:  # noqa: BLE001
				pass
			setattr(_LevityLogger, name, None)


class _LevityLogger(logging.Logger):
	__initiated__: ClassVar[bool] = False
	__config__: ClassVar[SectionProxy] = lvdash.config["Logging"]
	logDir: ClassVar[Path] = Path(lvdash.paths.log)
	errorLogDir: ClassVar[Path]
	logPath: ClassVar[Path]

	_description_to_level: ClassVar[Dict[str, int]] = {
		'verbose': 0,
		'very-verbose': 1,
		'extra-verbose': 2,
		'extremely-verbose': 3,
		'obnoxiously-verbose': 4,
		'spam': 5,
	}

	fileHandler: ClassVar[RichHandler]
	consoleHandler: ClassVar[RichHandler]

	LOGGING_DEFAULT_CONFIG: ClassVar[dict] = {
		"Logging": {
			"level":                   "WARNING",
			"verbosity":               "0",
			"encoding":                "utf-8",
			"logTimeFormat":           "%m/%d/%y %H:%M:%S",
			"logFileWidth":            "120",
			"rich":                    "1",
			"plain":                   "0",
			"tracebackLocals":         "0",
		}
	}


	class DuplicateFilter(logging.Filter):
		previousLogs = deque([[] for _ in range(5)], maxlen=5)

		def filter(self, record):
			if (path := record.pathname).endswith("__init__.py"):
				record.pathname = path.replace("__init__.py", "")
			p = Path(record.pathname)
			if p.is_relative_to(libPath := Path(lvdash.paths.lib)):
				record.pathname = str(p.relative_to(libPath)).replace("/", ".").rstrip(".py")
			else:
				record.pathname = str(p)
			current_log = (record.module, record.levelno, record.msg)
			if current_log in self.previousLogs:
				return False
			self.previousLogs.append(current_log)
			return True


	duplicateFilter: ClassVar[DuplicateFilter] = DuplicateFilter()

	def __init__(self, name: str, level: int | str = None):
		level = level or self.root.level
		super().__init__(name, level=level)
		self.addFilter(self.duplicateFilter)

	@classmethod
	def _test_log_level_name(cls, level: str) -> bool:
		level = level.upper().split('@', 1)[0]
		return level in logging._nameToLevel

	@classmethod
	def install(cls) -> None:
		if not lvdash.config.has_section("Logging"):
			lvdash.config.read_dict(cls.LOGGING_DEFAULT_CONFIG)
			lvdash.config.save()

		os.environ["PYTHONIOENCODING"] = 'utf-8'

		logging.addLevelName(5, "VERBOSE")
		logging.addLevelName(4, "VERBOSE@1")
		logging.addLevelName(3, "VERBOSE@2")
		logging.addLevelName(2, "VERBOSE@3")
		logging.addLevelName(1, "VERBOSE@4")
		logging.addLevelName(0, "SPAM")

		theme = Theme(
			{
				"logging.level.verbose":   Style(color="#0b67b2"),
				"logging.level.verbose@1": Style(color="#0b7ece"),
				"logging.level.verbose@2": Style(color="#28835f"),
				"logging.level.verbose@3": Style(color="#105e17"),
				"logging.level.verbose@4": Style(color="#115016"),
				"logging.level.spam":      Style(color="#0d4813"),
			}
		)

		# If the ENV variable LEVITY_BUILDING is set, log levels should be set to ERROR
		if not lvdash.isBuilding:
			level = cls.determineLogLevel()
			console_level = cls.determineLogLevel('console', default=level)
			# Warnings only unless asked otherwise: the file and the status bar follow `level`.
			# (They used to default to "everything" and "verbose", and rendering ~1,500 records
			# per data update through rich was a third of the CPU on a small display.)
			file_level = cls.determineLogLevel('file', default=level)
			status_bar_level = cls.determineLogLevel('status-bar', default=level)
			logtail_level = cls.determineLogLevel('logtail', default=1)
		else:
			level = console_level = file_level = status_bar_level = logtail_level = logging.ERROR

		handlers = []

		if cls._parse_bool(os.environ.get('LEVITY_TELEMETRY', '0')):
			install_sentry()
			install_log_tail(handlers, logtail_level)

		cls.__ensureFoldersExists()
		# Frontend and backend used to share one file (LevityDash.log): two
		# independent RotatingFileHandlers rotating the same path could race
		# each other's close/rename/reopen - see RichRotatingLogHandlerProxy's
		# emit() fix. Giving each process its own file removes the race
		# outright rather than just tolerating it. LEVITYDASH_PROCESS_ROLE is
		# set by the package-level LevityDash/backend.py entry point, before
		# anything else in the import chain runs.
		role = os.environ.get('LEVITYDASH_PROCESS_ROLE', 'frontend')
		logName = 'LevityDash.log' if role == 'frontend' else f'LevityDash-{role}.log'
		cls.logPath = Path(cls.logDir, logName)
		columns = shutil.get_terminal_size((200, 20)).columns - 2
		fileColumns = lvdash.config.getOrSet('Logging', 'logFileWidth', '120', lvdash.config.getint)
		timeFormat = lvdash.config.getOrSet('Logging', 'logTimeFormat', '%m/%d/%y %H:%M:%S', str)

		# rich's per-record markup parsing and (especially) its traceback
		# repr of every local variable are expensive and, worse, unsafe:
		# reprs a live Qt object mid-exception from whatever thread raised,
		# which can crash if that object is concurrently mutated elsewhere
		# (see the Graph.py render-race SIGSEGV). Both are opt-in now -
		# tracebacks_show_locals defaults off outright since it's a
		# correctness hazard, not just a perf one.
		# `rich = 0` / LEVITY_LOG_RICH=0 turns rich off; `plain = 1` / LEVITY_LOG_PLAIN=1 is the same
		# switch the other way round. Either one off (and the env var beats the config) gives plain logging.
		plainLogging = cls._parse_bool(
			os.environ.get('LEVITY_LOG_PLAIN', lvdash.config.getOrSet('Logging', 'plain', '0', str))
		) or False
		richLogging = cls._parse_bool(
			os.environ.get('LEVITY_LOG_RICH', lvdash.config.getOrSet('Logging', 'rich', '1', str))
		)
		if richLogging is False:
			plainLogging = True
		showLocals = cls._parse_bool(
			os.environ.get('LEVITY_LOG_SHOW_LOCALS', lvdash.config.getOrSet('Logging', 'tracebackLocals', '0', str))
		) or False

		# Kept independent of plainLogging - used for ad hoc console.print()
		# debug calls (stateful.py, Menus.py), not the hot logging path.
		richConsole = Console(
			soft_wrap=True,
			force_terminal=True,
			no_color=False,
			force_interactive=True,
			tab_size=2,
			width=columns,
			log_time_format=timeFormat,
			theme=theme,
		)

		if plainLogging:
			formatter = logging.Formatter(fmt='%(asctime)s %(levelname)-9s %(pathname)s: %(message)s', datefmt=timeFormat)

			consoleHandler = logging.StreamHandler()
			consoleHandler.setFormatter(formatter)
			consoleHandler.setLevel(console_level)

			richRotatingFileHandler = RotatingFileHandler(
				filename=cls.logPath,
				encoding=lvdash.config.getOrSet('Logging', 'encoding', 'utf-8', str),
				maxBytes=int(lvdash.config.getOrSet('Logging', 'rolloverSize', '10mb', lvdash.config.configToFileSize)),
				backupCount=int(lvdash.config.getOrSet('Logging', 'rolloverCount', '5', lvdash.config.getint)),
			)
			richRotatingFileHandler.setFormatter(formatter)
		else:
			consoleFile = Console(
				tab_size=2,
				soft_wrap=True,
				no_color=True,
				width=fileColumns,
			)
			consoleHandler = LevityHandler(
				console=richConsole,
				log_time_format=timeFormat,
				tracebacks_show_locals=showLocals,
				tracebacks_suppress=suppressedModules,
				locals_max_length=5,
				locals_max_string=200,
				markup=True,
				show_path=False,
				tracebacks_width=columns,
				rich_tracebacks=True,
				omit_repeated_times=False,
				level=console_level,
			)

			richRotatingFileHandler = RichRotatingLogHandlerProxy(
				encoding=lvdash.config.getOrSet('Logging', 'encoding', 'utf-8', str),
				console=consoleFile,
				show_path=False,
				markup=True,
				log_time_format=timeFormat,
				rich_tracebacks=True,
				omit_repeated_times=False,
				tracebacks_suppress=suppressedModules,
				tracebacks_show_locals=showLocals,
				tracebacks_width=fileColumns,
				locals_max_string=200,
				filename=cls.logPath,
				maxBytes=int(lvdash.config.getOrSet('Logging', 'rolloverSize', '10mb', lvdash.config.configToFileSize)),
				backupCount=int(lvdash.config.getOrSet('Logging', 'rolloverCount', '5', lvdash.config.getint)),
			)
		cls.propagate = True

		richRotatingFileHandler.setLevel(file_level)

		cls.fileHandler = richRotatingFileHandler
		cls.consoleHandler = consoleHandler
		cls.console = richConsole
		cls.statusBarHandler = StatusBarHandler()
		cls.statusBarHandler.setLevel(status_bar_level)

		# The file is written on a thread of its own: a flush, a rollover or a slow disk used to stop the GUI thread for 50-110 ms inside `emit`.
		# The console is too: Rich formatting of a burst of warnings (a source re-check at start-up) held the GUI thread for 100-250 ms.
		# LEVITY_LOG_SYNC=1 writes in the calling thread again (for chasing a crash where the last line must be on disk).
		if os.environ.get('LEVITY_LOG_SYNC', '').lower() in ('1', 'true', 'yes'):
			fileSide = richRotatingFileHandler
			consoleSide = consoleHandler
		else:
			import atexit
			import queue
			records = queue.SimpleQueue()
			fileSide = _KeepRecordQueueHandler(records)
			cls.fileListener = QueueListener(records, richRotatingFileHandler, respect_handler_level=True)
			cls.fileListener.start()
			consoleRecords = queue.SimpleQueue()
			consoleSide = _KeepRecordQueueHandler(consoleRecords)
			cls.consoleListener = QueueListener(consoleRecords, consoleHandler, respect_handler_level=True)
			cls.consoleListener.start()
			atexit.register(drainLog)
		handlers += [consoleSide, fileSide, cls.statusBarHandler]

		logging.setLoggerClass(_LevityLogger)

		logging.basicConfig(handlers=handlers, format="%(message)s", level=level)

	@classmethod
	def __ensureFoldersExists(cls):
		if not cls.logDir.exists():
			cls.logDir.mkdir(parents=True)

	@classmethod
	def determineLogLevel(
		cls,
		prefix: str = '',
		env_prefix: str = None,
		arg_prefix: str = None,
		config_prefix: str = None,
		default: str | int = None,
	) -> str:

		if prefix not in {'', 'console', 'status_bar', 'file', 'logtail'}:
			key = ''

		# Priority: args > config > env > default

		keys = cls._make_keys(arg_prefix, config_prefix, env_prefix, prefix)

		level: int = -1
		verbosity = None

		inDebug = bool(gettrace())

		# --- args ---

		# determine verbosity level from args
		args = cls._make_argparse(keys)
		keys_prefix = f"{keys.prefix}_" if keys.prefix else ''

		verbosity_arg = getattr(args, f'{keys_prefix}verbosity', None)
		if verbosity_arg is not None:
			verbosity = cls._parse_verbosity(verbosity_arg)

		# parse -v flag
		if (v := getattr(args, 'v', None)) is not None:
			if verbosity is not None:
				verbosity = max(v, verbosity)
			else:
				verbosity = v

		# determine level from args
		verbose_arg = getattr(args, f'{keys_prefix}verbose', None)
		debug_arg = getattr(args, f'{keys_prefix}debug', None)
		level_arg = getattr(args, f'{keys_prefix}level', None)
		if verbose_arg or (v is not None):
			level = 5
		elif debug_arg:
			level = 10
		elif level_arg is not None:
			level = cls._parse_level(level_arg)

		# --- config ---
		# determine level from config
		if level == -1 and keys.config.level in cls.__config__:
			level = cls.__config__[keys.config.level]
			if isinstance(level, str):
				if level.isdigit():
					level = int(level)
				elif level.upper() in logging_levels:
					level = logging_levels[level.upper()]
			elif isinstance(level, int):
				level = sorted((0, level, 50))[0]

		# determine verbosity from config
		if verbosity is None and keys.config.verbosity in cls.__config__:
			verbosity = cls._parse_verbosity(cls.__config__[keys.config.verbosity])

		# --- env ---
		# determine verbosity from env
		if verbosity is None and keys.env.verbosity in os.environ:
			verbosity = cls._parse_verbosity(os.environ[keys.env.verbosity])

		# determine level from env
		if level == -1:
			# determine verbose from env
			if env_verbose := os.environ.get(keys.env.verbose, False):
				env_verbose = cls._parse_bool(env_verbose)
				if env_verbose:
					level = 5
			# determine debug from env
			elif env_debug := os.environ.get(keys.env.debug, False):
				env_debug = cls._parse_bool(env_debug)
				if env_debug:
					level = 10
			elif (level_env := os.environ.get(keys.env.level, None)) is not None:
				level = cls._parse_level(level_env)

		if verbosity is None or not isinstance(verbosity, int):
			verbosity = 0

		if level == -1 and default is not None:
			if isinstance(default, str):
				default = logging_levels.get(default.upper(), 20)
			level = default

		if verbosity and -1 < level <= 5:
			level -= verbosity

		return logging.getLevelName(level)

	@classmethod
	def _parse_verbosity(cls, verbosity_value: str | int) -> int:
		if isinstance(verbosity_value, str):
			if verbosity_value.isdigit():
				return int(verbosity_value)
			elif verbosity_value.upper() in logging_levels:
				verbosity = verbosity_value.split('@')
				if len(verbosity) == 1:
					return 0 if verbosity[0].upper() == 'VERBOSE' else 5
				else:
					_, verbosity = *verbosity, 0
					return int(verbosity)
			elif (l := verbosity_value.lower()) in cls._description_to_level:
				return cls._description_to_level[l]
		elif isinstance(verbosity_value, int):
			return verbosity_value
		return 0

	@staticmethod
	def _parse_bool(value: str | int) -> bool | None:
		if isinstance(value, str):
			value = value.lower()
			if value in {'1', 'true', 't', 'yes', 'y', 'on'}:
				return True
			elif value in {'0', 'false', 'f', 'no', 'n', 'off'}:
				return False
			else:
				return None
		elif isinstance(value, int):
			return bool(value)

	@classmethod
	def _parse_level(cls, level: str | int) -> int:
		if isinstance(level, str):
			if level.isdigit():
				return int(level)
			elif level.upper() in logging_levels:
				return logging_levels[level.upper()]
		elif isinstance(level, int):
			return sorted((0, level, 50))[0]
		return 20

	@classmethod
	def _make_keys(cls, arg_prefix, config_prefix, env_prefix, prefix) -> Dotty:
		keys = Dotty({
			'prefix': prefix,
			'args': Dotty({}),
			'config': Dotty({}),
			'env': Dotty({}),
		})

		if arg_prefix is None:
			arg_prefix = prefix
		if arg_prefix and not arg_prefix.endswith('-'):
			arg_prefix += '-'
		keys.args.debug = f"--{arg_prefix}debug"
		keys.args.verbose = f"--{arg_prefix}verbose"
		keys.args.verbosity = f"--{arg_prefix}verbosity"
		keys.args.level = f"--{arg_prefix}level"

		if config_prefix is None:
			config_prefix = prefix
		if config_prefix and not config_prefix.endswith('-'):
			config_prefix += '-'
		keys.config.level = f"{config_prefix}level"
		keys.config.verbosity = f"{config_prefix}verbosity"

		if env_prefix is None:
			env_prefix = prefix.upper()
		if env_prefix and not env_prefix.endswith('_'):
			env_prefix += '_'
		keys.env.debug = f"LEVITY_{env_prefix}DEBUG"
		keys.env.verbose = f"LEVITY_{env_prefix}VERBOSE"
		keys.env.level = f"LEVITY_{env_prefix}LOG_LEVEL"
		keys.env.verbosity = f"LEVITY_{env_prefix}VERBOSITY"

		return keys

	@classmethod
	def _make_argparse(cls, keys: Dotty) -> argparse.Namespace:
		parser = lvdash.args.logging_group

		debug_flags = [keys.args.debug]
		level_flags = [keys.args.level]

		if keys.prefix == '':
			parser.add_argument('-v', action='count')
			level_flags.append('-l')
			debug_flags.append('-d')

		parser.add_argument(keys.args.verbose, action='store', default=None)
		parser.add_argument(keys.args.verbosity, action='store', default=None, type=int, choices=range(0, 6))
		parser.add_argument(*debug_flags, action='store_true', default=None)
		parser.add_argument(*level_flags, type=str, default=None, choices=['verbose', 'debug', 'info', 'warning', 'error', 'critical'])
		return lvdash.parse_args()

	@property
	def VERBOSE(self):
		return logging.getLevelName('VERBOSE')

	@property
	def VERBOSITY(self):
		return logging.getLevelName('VERBOSE') - self.verbosity(5)

	@classmethod
	def verbosity(cls, forLevel: str | int = 20) -> int:
		if isinstance(forLevel, str):
			forLevel = logging.getLevelName(forLevel.upper())
		if forLevel > 5:
			return 0
		verb = _LevityLogger.__config__.getint('verbosity', None)
		if verb is None:
			verb = 5 - forLevel
			cls.__config__['verbosity'] = str(verb)
			cls.__config__.parser.save()
		return verb

	def wants(self, verbosity: int = 0) -> bool:
		"""Whether any handler of this logger's chain would take a `verbose` record of that verbosity. `verbose` goes
		straight to `_log`, past the logger's own level, so this is the one check a hot path can make before it builds a
		message, and `verbose` makes it before it builds a record."""
		level = max(self.VERBOSE - verbosity, 0)
		logger = self
		while logger is not None:
			for handler in logger.handlers:
				if handler.level <= level:
					return True
			if not logger.propagate:
				break
			logger = logger.parent
		return False

	def verbose(self, msg: str, verbosity: int = 0, *args, **kwargs):
		# Every call used to build a LogRecord (a `findCaller` stack walk, a uuid) and hand it to every handler, to be
		# thrown away by their levels: 50 of them in a graph's render, on the GUI thread (stall log from the display, 12-08).
		if not self.wants(verbosity):
			return
		self._log(max(self.VERBOSE - verbosity, 0), msg, args, **kwargs)

	@classmethod
	def openLog(cls):
		webbrowser.open(cls.logPath.as_uri())

	def setLevel(self, level: int | str, *handler: str) -> None:
		self.verbose(
			f"Log {handler or self.name} set to level {logging.getLevelName(level) if isinstance(level, int) else level}",
			verbosity=5
		)
		if not handler:
			super().setLevel(level)
		if 'console' in handler:
			self.console.setLevel(level)
		if 'file' in handler:
			self.file.setLevel(level)
		if 'status-bar' in handler:
			self.status_bar.setLevel(level)
		if 'all' in handler:
			self.setLevel(level, 'console', 'file', 'status-bar')

	#: What the Logs menu offers, loudest last.
	RUNTIME_LEVELS = (('Error', 40), ('Warning', 30), ('Info', 20), ('Debug', 10), ('Verbose', 5))

	@classmethod
	def _handlerFor(cls, target: str) -> logging.Handler:
		return {'log': cls.fileHandler, 'status-bar': cls.statusBarHandler}[target]

	@classmethod
	def runtimeLevel(cls, target: str) -> int:
		"""The level `target` ('log' or 'status-bar') filters at now."""
		return cls._handlerFor(target).level

	@classmethod
	def setRuntimeLevel(cls, target: str, level: int) -> None:
		"""Change a level while the app runs. Lasts until restart; nothing is saved.

		'log' sets the log file and the console together. The root logger drops to
		the lowest level any handler wants, or those records would never reach it.
		"""
		handlers = [cls.fileHandler, cls.consoleHandler] if target == 'log' else [cls._handlerFor(target)]
		for handler in handlers:
			handler.setLevel(level)
		logging.getLogger().setLevel(min(cls.fileHandler.level, cls.consoleHandler.level, cls.statusBarHandler.level))

	def setVerbosity(self, level: int):
		self.fileHandler.setLevel(5 - level)
		self.__config__['verbosity'] = str(level)
		self.__config__.parser.save()
		self.verbose(
			f"Log {self.name} set to verbosity {level}",
			verbosity=5
		)


class PrettyErrorLogger(_LevityLogger):


	@classmethod
	def folderSize(cls, path, level=None, excludeFolders: bool = False) -> int:
		if level is not None:
			if level <= 0:
				return 0
			level -= 1
		totalFolderSize = 0
		for file in path.iterdir():
			if file.is_dir():
				if excludeFolders:
					continue
				totalFolderSize += cls.folderSize(file, level)
			else:
				totalFolderSize += file.stat().st_size
		return totalFolderSize

	@classmethod
	def allFiles(cls, path: Path, level=None, excludeFolders: bool = False) -> iter:
		if level is not None:
			if level <= 0:
				return []
			level -= 1

		for file in path.iterdir():
			if file.is_dir():
				if excludeFolders:
					continue
				for f in cls.allFiles(file, level):
					yield f
			else:
				yield file

	@classmethod
	def removeOldestFile(cls, path):
		files = list(cls.allFiles(path, 1))
		files = sorted(files, key=lambda x: x.stat().st_mtime)
		if len(files) > 0:
			files[0].unlink()

	@classmethod
	def removeOlderThan(cls, path, delta):
		cutoff = datetime.now() - delta
		for file in cls.allFiles(path):
			if datetime.fromtimestamp(file.stat().st_mtime) < cutoff:
				os.remove(file)

	@classmethod
	def cleanupLogFolder(cls):
		maxLogFolderSize = int(lvdash.config.getOrSet('Logging', 'maxLogFolderSize', '200mb', lvdash.config.configToFileSize))
		maxAge: timedelta = lvdash.config.getOrSet('Logging', 'maxLogAge', '7 days', lvdash.config.configToTimeDelta)
		maxPrettyErrorsSize = int(lvdash.config.getOrSet('Logging', 'maxPrettyErrorsFolderSize', '50mb', lvdash.config.configToFileSize))

		if cls.folderSize(cls.logDir, 1) > maxLogFolderSize:
			cls.removeOldestFileToFitSize(cls.logDir, maxLogFolderSize)

		if cls.folderSize(cls.errorLogDir) > maxPrettyErrorsSize:
			cls.removeOldestFileToFitSize(cls.errorLogDir, maxPrettyErrorsSize)

		cls.removeOlderThan(cls.logDir, maxAge)
		cls.removeOlderThan(cls.errorLogDir, maxAge)

	@classmethod
	def removeOldestFileToFitSize(cls, path, maxSize):
		def filesToRemoveToFitSize(path_, amountToFree_):
			files = list(cls.allFiles(path_, excludeFolders=True))
			files = sorted(files, key=lambda x: x.stat().st_mtime, reverse=True)
			total = 0
			while total < amountToFree_ and files:
				file = files.pop()
				total += file.stat().st_size
				yield file

		if (amountToFree := cls.folderSize(path, excludeFolders=True) - maxSize) > 0:
			list(map(os.remove, filesToRemoveToFitSize(path, amountToFree)))

	def genPrettyErrorFileName(self, _type, value, *_) -> Path:
		timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
		fileName = f"{timestamp}_{_type.__name__}_{value.__class__.__name__}_{value.__class__.__module__}.html"
		return self.errorLogDir.joinpath(fileName)

	def prettyErrorLogger(self, _type, value, tb) -> None:
		self.exception(
			f"Uncaught exception: {_type.__name__}", exc_info=(_type, value, tb)
		)
		# if self.savePrettyErrors:
		# 	console = self.fileHandler.console
		# 	console.save_html(path=self.genPrettyErrorFileName(_type, value, tb), inline_styles=False)

unitcornLog = logging.getLogger("unitcorn")
unitcornLogUtils = unitcornLog.getChild("utils")
unitcornLogConfig = unitcornLog.getChild("config")
unitcornLogUtils.setLevel(logging.INFO)
unitcornLogConfig.setLevel(logging.INFO)
unitcornLog.setLevel(logging.INFO)

logging.getLogger("urllib3").setLevel(logging.ERROR)
logging.getLogger("urllib3.connectionpool").setLevel(logging.ERROR)
logging.getLogger("bleak").setLevel(logging.ERROR)

_LevityLogger.install()
LevityLogger: _LevityLogger = _LevityLogger('Levity')

LevityPluginLog = LevityLogger.getChild("Plugins")
LevityUtilsLog = LevityLogger.getChild("Utils")
lvdash.config.setLogger(LevityLogger.getChild('LevityConfig'))

debug_log = LevityLogger.level <= logging.DEBUG

__builtins__['DEBUG']: bool = (debug := debug_log or bool(os.environ.get('DEBUG', False)))
__builtins__['console'] = _LevityLogger.console

__all__ = ["LevityLogger", "LevityPluginLog", "LevityUtilsLog", 'debug']
