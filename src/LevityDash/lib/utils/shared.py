from PySide6 import QtCore
from abc import abstractmethod
from collections.abc import Sequence
from difflib import SequenceMatcher
from functools import cached_property, lru_cache, partial, wraps, reduce
from gc import get_referrers
from inspect import getfullargspec
from multiprocessing.pool import ThreadPool
from rich.repr import rich_repr
from threading import Thread
from traceback import format_exc, print_exc

from LevityDash import LevityDashboard
from statekit import ActionPool, ActionPoolItemInstance, block_pools, defer, SubActionPool
from qolkit import (
	clearCacheAttr, DeepChainMap, DotDict, get, guarded_cached_property, IgnoreOr, Index, Infix, OrderedSet,
	OrUnset, recursiveRemove, remove_empty_dicts, sortDict, Unset, UnsetKwarg,
)

try:
	from locale import setlocale, LC_ALL, nl_langinfo, RADIXCHAR, THOUSEP

	setlocale(LC_ALL, '')
	RADIX_CHAR = nl_langinfo(RADIXCHAR) or '.'
	GROUPING_CHAR = nl_langinfo(THOUSEP) or ','
except ImportError:
	RADIX_CHAR = '.'
	GROUPING_CHAR = ','

import operator as __operator
from sys import exc_info, float_info, platform as _platform

from collections import namedtuple, defaultdict, ChainMap

import re
import unitcorn as wu
from datetime import date, datetime, timedelta, timezone

import numpy as np
from dateutil.parser import parse as dateParser
from math import inf, isfinite, sqrt, degrees, atan2
from numpy import cos, radians, sin
from PySide6.QtGui import QPainterPath, QVector2D
from pytz import utc
from unitcorn import Measurement

from time import time
from typing import (
	Any, Awaitable, Callable, Coroutine, ForwardRef, Generic, Hashable, Iterable, List, Mapping,
	Optional,
	Tuple,
	Type,
	TypeAlias, TypeVar, Union, Set, ClassVar, Dict, Protocol, runtime_checkable,
)
from types import MethodType, NoneType, GeneratorType, FunctionType

from enum import Enum, EnumMeta, IntFlag, EnumType

from PySide6.QtCore import QObject, QPointF, QRectF, QSizeF, QThread, QTimer, Signal, Qt, Slot
from PySide6.QtWidgets import QApplication, QGraphicsRectItem, QGraphicsItem

from LevityDash.lib.utils import utilLog

numberRegex = re.compile(fr"""
	(?P<number>
	[-+]?
	([\d{GROUPING_CHAR}]+)?
	([{RADIX_CHAR}]\d+)?)
	""", re.VERBOSE)

golden = GOLDEN_RATIO = (1 + sqrt(5))/2
inverse_golden = INVERSE_GOLDEN_RATIO = 1/golden

# Re-exported so existing `from ...utils(.shared) import classproperty` sites
# keep working; defined in a dependency-free leaf module so it can also be
# imported during very early init (config.py) without the utils/log chain.
from LevityDash.lib._descriptors import classproperty


#: Every caller of `simpleRequest` is on a startup path, so a stalled socket
#: stalls the whole app rather than one request.
REQUEST_TIMEOUT_S = 10


def simpleRequest(url: str, timeout: float = REQUEST_TIMEOUT_S) -> dict:
	"""Fetch and decode JSON, refusing to wait forever.

	`urlopen` without a timeout waits on the socket indefinitely. That is not
	an error, so the `except Exception` fallbacks around callers never fire:
	`guessLocation` (config.py) simply hung at startup whenever ipapi.co
	answered slowly or rate-limited, and the app never finished booting.
	"""
	from urllib.request import urlopen, Request
	from json import loads
	r = Request(url)
	with urlopen(r, timeout=timeout) as response:
		return loads(response.read())


T_ = TypeVar('T_')
Self: TypeAlias = TypeVar('Self')

__pdoc__ = {
	'_Panel': False
}


class _Panel(QGraphicsRectItem):

	def isValid(self) -> bool:
		return self.rect().isValid()

	def size(self) -> QSizeF:
		return self.rect().size()


class ClosestMatchEnumMeta(EnumType):
	"""
	EnumMeta that allows for fuzzy matching of enum members.
	There are a lot of improvements that need to be done, but it works for now.

	TODO
	----
	- [ ] Allow for matching member values instead of just names with keyword argument
	- [ ] Refactor fuzzy matching out of __getitem__ into it's own method
	"""

	_firstLetters: Set[str]
	# The first letter of each member name used for quick matching

	_allMembersUnique: bool
	# Whether all the first letters of the members are unique

	@classmethod
	def decode(cls, value):
		return cls[value]

	@staticmethod
	def _check_for_existing_members_(class_name, bases):
		for chain in bases:
			for base in chain.__mro__:
				if isinstance(base, ClosestMatchEnumMeta):
					continue
				if issubclass(base, Enum) and base._member_names_:
					raise TypeError(
						"%s: cannot extend enumeration %r"
						% (class_name, base.__name__)
					)

	@staticmethod
	def _get_mixins_(class_name, bases):
		"""
		Returns the type for creating enum members, and the first inherited
		enum class.

		bases: the tuple of bases that was given to __new__
		"""
		santized_bases = []
		extracted_bases = set()
		for base in bases:
			if not isinstance(base, ClosestMatchEnumMeta):
				santized_bases.append(base)
			else:
				for mixin in base.__bases__:
					if mixin not in extracted_bases:
						extracted_bases.add(mixin)
						santized_bases.append(mixin)
		return EnumMeta._get_mixins_(class_name, tuple(santized_bases))

	def __instancecheck__(self, instance):
		return super().__instancecheck__(instance) or isinstance(type(instance), ClosestMatchEnumMeta)

	def __new__(metacls, cls, bases, classdict, **kwds):
		enum_class = super().__new__(metacls, cls, bases, classdict, **kwds)

		for k, v in metacls.__dict__.items():
			if not k.startswith('_'):
				setattr(enum_class, k, v)

		extended_from = next((base for base in bases if isinstance(base, ClosestMatchEnumMeta)), None)

		if extended_from is not None:
			enum_class._member_names_ = [*extended_from._member_names_, *enum_class._member_names_]

		if not isinstance(enum_class._member_map_, ChainMap):
			if extended_from is None:
				enum_class._member_map_ = ChainMap(enum_class._member_map_)
			else:
				assert isinstance(extended_from._member_map_, ChainMap)
				enum_class._member_map_ = extended_from._member_map_.new_child(enum_class._member_map_)

		uniqueLetters = {k[0].casefold() for k in enum_class.__members__.keys()}
		setattr(enum_class, '_firstLetters', uniqueLetters)
		setattr(enum_class, '_allMembersUnique', len(uniqueLetters) == len(enum_class.__members__))
		return enum_class

	def __getitem__(cls, name):
		if isinstance(name, str):
			if name not in cls.__members__:
				name = name.title()
				if name not in cls.__members__:
					firstLetter = name[0].casefold()
					if cls._allMembersUnique and firstLetter in cls._firstLetters:
						weightedName = next(v for k, v in cls.__members__.items() if k.startswith(name[0]))
						if len(name) == 1 and name.casefold() == weightedName.name[0].casefold():
							return weightedName
						weightedName = weightedName.name
					else:
						weightedName = None

					# Truncate the member names to the length of the shortest member name
					# This prevents bad matches where short names are scored lower than long names
					# even when the short name is more similar to the long name
					maxNameLength = max(len(k) for k in cls.__members__.keys())
					truncatedNames = [i.ljust(maxNameLength) for i in list(cls.__members__.keys())]
					guessedMame = closestStringInList(name, truncatedNames).strip()
					if weightedName is not None and weightedName != name:
						weightedNameScore = levenshtein(name, weightedName)
						guessedNameScore = levenshtein(name, guessedMame)
						ratio = guessedNameScore/weightedNameScore
						if ratio < 0.8:
							return cls.__members__[weightedName]
					return cls.__members__[guessedMame]
			return cls.__members__[name]

		if isinstance(name, int):
			if name == 0:
				return cls
			return cls(name)

	def representer(cls, dumper, data):
		if isinstance(data.value, str):
			return dumper.represent_str(data.value)
		return dumper.represent_scalar('tag:yaml.org,2002:str', data.name)


def find_name(obj):
	for referrer in get_referrers(obj):
		if isinstance(referrer, dict):
			for k, v in referrer.items():
				if v is obj:
					return k
	return None





Auto = object()
DType = TypeVar('DType')
Numeric = Union[int, float, complex, np.number, Measurement]
LOCAL_TIMEZONE = datetime.now(timezone.utc).astimezone().tzinfo


def utcCorrect(utcTime: datetime, tz: timezone = None):
	"""Correct a datetime from utc to local time zone"""
	return utcTime.replace(tzinfo=utc).astimezone(tz or LOCAL_TIMEZONE)


def matchWildCard(x, y, wildcard: str = '*', namedWildcard: str = '@') -> bool:
	return x == y or any(str(i).startswith(namedWildcard) or i == wildcard for i in (x, y))


def removeSimilar(input_, compare):
	new = []
	for i, j in zip(input_, compare):
		if i != j:
			new.append(i)
	return new + list(input_[len(new) + 1:])


def overlaps(input_, compare, recursive=False):
	if not any(startArray := [matchWildCard(input_[0], i) for i in compare]):
		return []
	else:
		start = startArray.index(True)
		end = start

	it = iter(compare[start:])

	for i in input_:
		try:
			n = next(it)

			# if the value matches, continue
			if matchWildCard(i, n):
				end += 1
				continue
			else:
				remainder = compare[compare.index(input_[0], start + 1):]
				value = overlaps(input_, remainder)
				return value

		except StopIteration:
			return [(compare[start:end])]
	if end == len(compare):
		return compare[start:end]
	else:
		if recursive:
			remainder = overlaps(input_, compare[compare.index(input_[0], start + 1):], recursive=recursive)
			value = compare[start:end]
			if isinstance(remainder[0], list):
				return [value, *remainder]
			return [value, remainder]
		else:
			return [compare[start:end]]


def subsequenceCheck(input_: List[str], compare: List[str], strict: bool = False) -> bool:
	'''
	Compare two lists to determine if input is a subsequence of compare with wildcard _values respected
	:param input_: possible subsequence
	:type input_: Iterable
	:param compare: sequence to compare against
	:type compare: Iterable
	:return: True if input is a subsequence of compare, False otherwise
	:rtype: bool
	:param strict: if True, input length must match compare length
	:type strict: bool
	'''
	if strict:
		if len(input_) != len(compare):
			return False
	# if the first value of the input is not in the compare sequence, return False
	if not any(startArray := [matchWildCard(input_[0], i) for i in compare]):
		return False
	# otherwise, find the index of the that first value in compare
	else:
		start = startArray.index(True)

	# ignore everything before the first value of the input
	it = iter(compare[start:])

	# iterate through the input and compare against the compare sequence
	for i in input_:
		try:
			n = next(it)

			# if the value matches, continue
			if matchWildCard(i, n):
				continue
			else:
				# otherwise, start over with the remaining _values of the compare sequence
				remainder = list(it)
				return subsequenceCheck(input_, remainder, strict)

		# if the compare sequence is exhausted, return False
		except StopIteration:
			return False
	return True


def closest(lst: List, value, returnIndex: bool = False) -> Union[int, float, Tuple[int, float]]:
	lst = np.asarray(lst)
	idx = (np.abs(lst - value)).argmin()
	if returnIndex:
		return idx
	return lst[idx]


def closestCeil(lst: List, value):
	lst = np.asarray(lst)
	idx = (np.abs(lst - value)).argmin()
	newVal = lst[idx]
	if newVal > value:
		return newVal
	else:
		return lst[min(idx + 1, len(lst) - 1)]


def closestFloor(lst: List, value):
	lst = np.asarray(lst)
	idx = (np.abs(lst - value)).argmin()
	newVal = lst[idx]
	if newVal < value:
		return newVal
	else:
		return lst[max(0, idx - 1)]


def closestString(seq1, seq2):
	'''levenshtein algorithm'''
	oneago = None
	thisrow = range(1, len(seq2) + 1) + [0]
	for x in range(len(seq1)):
		twoago, oneago, thisrow = oneago, thisrow, [0]*len(seq2) + [x + 1]
		for y in range(len(seq2)):
			delcost = oneago[y] + 1
			addcost = thisrow[y - 1] + 1
			subcost = oneago[y - 1] + (seq1[x] != seq2[y])
			thisrow[y] = min(delcost, addcost, subcost)
	return thisrow[len(seq2) - 1]


def closestStringInList(value, lst: list):
	values = [(i, levenshtein(i, value)) for i in lst]
	return min(values, key=lambda x: x[1])[0]


def levenshtein(source, target):
	if source is None or target is None:
		return inf
	if len(source) < len(target):
		return levenshtein(target, source)

	# So now we have len(source) >= len(target).
	if len(target) == 0:
		return len(source)

	# We call tuple() to force strings to be used as sequences
	# ('c', 'a', 't', 's') - numpy uses them as _values by default.
	source = np.array(tuple(source))
	target = np.array(tuple(target))

	# We use a dynamic programming algorithm, but with the
	# added optimization that we only need the last two rows
	# of the matrix.
	previous_row = np.arange(target.size + 1)
	for s in source:
		# Insertion (target grows longer than source):
		current_row = previous_row + 1

		# Substitution or matching:
		# Target and source items are aligned, and either
		# are different (cost of 1), or are the same (cost of 0).
		current_row[1:] = np.minimum(
			current_row[1:],
			np.add(previous_row[:-1], target != s))

		# Deletion (target grows shorter than source):
		current_row[1:] = np.minimum(
			current_row[1:],
			current_row[0:-1] + 1)

		previous_row = current_row

	return previous_row[-1]


MAX_TIMESTAMP_INT = 253402318800


def formatDate(value, tz: Union[str, timezone], utc: bool = False, format: str = ''):
	"""
	Convert a date string, int or float into a datetime object with an optional timezone setting
	and converting UTC to local time

	:param value: The raw date two be converted into a datetime object
	:param tz: Local timezone
	:param utc: Specify if the time needs to be adjusted from UTC to the local timezone
	:param format: The format string needed to convert to datetime
	:param microseconds: Specify that the int value is in microseconds rather than seconds
	:type value: str, int, float
	:type tz: pytz.tzinfo
	:type utc: bool
	:type format: str
	:type microseconds: bool

	:return datetime:

	"""
	tz = (timezone(tz) if isinstance(tz, str) else tz) or LOCAL_TIMEZONE

	if isinstance(value, str):
		try:
			if format:
				time = datetime.strptime(value, format)
			else:
				time = dateParser(value)
		except ValueError as e:
			utilLog.error('A format string must be provided.	Maybe dateutil.parser.parse failed?')
			raise e
	elif isinstance(value, (float, int)):
		if value > MAX_TIMESTAMP_INT:
			overBy = (value - MAX_TIMESTAMP_INT)//10
			if overBy > 0:
				value /= 10 ** overBy
		time = datetime.fromtimestamp(value)
	else:
		time = value
	return utcCorrect(time, tz) if utc else time.astimezone(tz)




@lru_cache(maxsize=256)
def _findCachedAttrs(cls: Type) -> Tuple[str, ...]:
	# Find all the class attributes that are a functools.cached_property
	return tuple([k for k, v in cls.__dict__.items() if isinstance(v, cached_property)])


def clearAllCacheAttr(obj: object):
	obj_cls = obj.__class__
	for cls in obj_cls.__mro__:
		if attrs := _findCachedAttrs(cls):
			clearCacheAttr(obj, *attrs)


def flattenArray(array: List[List[Any]]) -> List[Any]:
	return [item for sublist in array for item in sublist]


def getItemsWithType(*args: Union[List[Union[QObject, dict, Iterable]], type], recursive: bool = False) -> List[Any]:
	def isInstance(obj, args):
		args = tuple([arg for arg in args if isinstance(arg, type)])
		if isinstance(args, tuple):
			argNames = [arg.__name__ for arg in args]
			return obj.__class__.__name__ in argNames or isinstance(obj, args)
		return obj.__class__.__name__ == argNames.__name__ or isinstance(obj, args)

	def wrapAsIterable(item):
		if item is None:
			return None
		if hasattr(item, '__dict__'):
			item = [v for k, v in item.__dict__.items() if not k.startswith('_')]
		if isinstance(item, dict):
			item = list(item.values())
		if not isinstance(item, Iterable):
			return list(item)
		return [item]

	if args:
		T = tuple([item for item in args if isinstance(item, type)])
		if recursive:
			array = flattenArray([wrapAsIterable(item) for item in args if item is not None])
			array = [i for i in flattenArray([wrapAsIterable(item) for item in args]) if i is not None]
			return list({*flattenArray([[arg] if isInstance(arg, T) else [item for item in wrapAsIterable(arg) if isInstance(item, T)] for arg in array])})
		else:
			array = flattenArray([item if not isinstance(item, dict) else list(item.values()) for item in args if not isinstance(item, type)])
			return [i for i in array if isinstance(i, T)]
	return []


@runtime_checkable
class Mutable(Protocol):
	muted: bool
	_muteLevel: int

	def __hash__(self) -> int: ...

	def __enter__(self): ...

	def __exit__(self, exc_type, exc_val, exc_tb): ...

	@abstractmethod
	def setMute(self, mute: bool): ...


class BusyContext:
	blocker: ClassVar[QGraphicsItem | None] = None

	_tasks: ClassVar[Dict[Hashable, int]] = defaultdict(int)

	def __init__(self, mutable: Mutable | None = None, task: Hashable | None = None):
		self._mutable = mutable
		self._task = task

	@property
	def __taskHash__(self):
		hash_ = []
		if self._mutable is not None:
			hash_.append(hash(self._mutable))
		if self._task is not None:
			hash_.append(hash(self._task))
		return hash(*hash_)

	def __enter__(self):
		if isinstance(self._mutable, Mutable):
			self._mutable.muted = True
		qApp.setOverrideCursor(Qt.WaitCursor)
		BusyContext._tasks[self.__taskHash__] += 1
		return self

	def __exit__(self, exc_type, exc_val, exc_tb):
		BusyContext._tasks[self.__taskHash__] -= 1
		qApp.restoreOverrideCursor()
		if not BusyContext._tasks[self.__taskHash__]:
			BusyContext._tasks.pop(self.__taskHash__, None)
			if isinstance(self._mutable, Mutable):
				self._mutable.muted = False

	@classproperty
	def isBusy(cls) -> bool:
		return sum(cls._tasks.values()) > 0


class ColorStr(str):
	__last__ = ''

	BOLD = '\033[1m'
	UNDERLINE = '\033[4m'
	ITALIC = '\033[3m'

	MAGENTA = '\033[95m'
	BLUE = '\033[94m'
	CYAN = '\033[96m'
	GREEN = '\033[92m'
	YELLOW = '\033[93m'
	RED = '\033[91m'

	CLEAR = '\033[0m'

	@classmethod
	def bold(cls, string: str = None):
		string = str(string) or cls.__last__
		cls.__last__ = f'{ColorStr.BOLD}{string}{ColorStr.CLEAR}'
		return cls.__last__

	@classmethod
	def underline(cls, string: str = None):
		string = str(string) or cls.__last__
		cls.__last__ = f'{ColorStr.UNDERLINE}{string}{ColorStr.CLEAR}'

	@classmethod
	def italic(cls, string: str = None):
		string = str(string) or cls.__last__
		cls.__last__ = f'{ColorStr.ITALIC}{string}{ColorStr.CLEAR}'

	@classmethod
	def magenta(cls, string: str = None):
		string = str(string) or cls.__last__
		cls.__last__ = f'{ColorStr.MAGENTA}{string}{ColorStr.CLEAR}'
		return cls.__last__

	@classmethod
	def blue(cls, string: str = None):
		string = str(string) or cls.__last__
		cls.__last__ = f'{ColorStr.BLUE}{string}{ColorStr.CLEAR}'
		return cls.__last__

	@classmethod
	def cyan(cls, string: str = None):
		string = str(string) or cls.__last__
		cls.__last__ = f'{ColorStr.CYAN}{string}{ColorStr.CLEAR}'
		return cls.__last__

	@classmethod
	def green(cls, string: str = None):
		string = str(string) or cls.__last__
		cls.__last__ = f'{ColorStr.GREEN}{string}{ColorStr.CLEAR}'
		return cls.__last__

	@classmethod
	def yellow(cls, string: str = None):
		string = str(string) or cls.__last__
		cls.__last__ = f'{ColorStr.YELLOW}{string}{ColorStr.CLEAR}'
		return cls.__last__

	@classmethod
	def red(cls, string: str = None):
		string = str(string) or cls.__last__
		cls.__last__ = f'{ColorStr.RED}{string}{ColorStr.CLEAR}'
		return cls.__last__

	@classmethod
	def clear(cls, string: str = None):
		string = str(string) or cls.__last__
		cls.__last__ = f'{string}{ColorStr.CLEAR}'
		return cls.__last__


def mostly(*args) -> bool:
	return sum(1 if bool(i) else 0 for i in args)/len(args) > 0.5


def autoDType(a: Iterable) -> Optional[np.dtype]:
	if not a:
		return None
	if hasattr(a, 'array'):
		a = a.array
	a = np.array(a)
	mn = a.min()
	mx = a.max()

	if abs((a - a.astype(np.int64)).sum()) < 0.01:
		info = np.iinfo
		types = (np.int8, np.int16, np.int32, np.int64)
	else:
		info = np.finfo
		types = (np.float16, np.float32, np.float64)

	for t in types:
		if info(t).min <= mn and mx <= info(t).max:
			return t
	return


def makeNumerical(value: Any, castAs: type = int, using: Callable = None) -> Numeric:
	if isinstance(value, (int, float, complex, np.number)):
		value = castAs(value)
	elif isinstance(value, datetime):
		value = castAs(value.timestamp())
	elif isinstance(value, timedelta):
		value = castAs(value.total_seconds())
	else:
		value = using(value)
	if using is not None:
		value = using(value)
	return value


def getFirstList(a: List, default: Any = None) -> Any:
	if a:
		return a[0]
	return default


def getLastList(a: List, default: Any = None) -> Any:
	if len(a):
		return a[-1]
	return default


def closest_point_on_path(rect: QRectF, path: QPainterPath) -> QPointF:
	point = rect.center()

	if path.isEmpty():
		return point

	p = QPainterPath()
	p.addRect(rect)
	path = path.intersected(p)

	vec = QVector2D(point)
	poly = path.toFillPolygon()
	minDist = float_info.max

	for k in range(poly.count()):
		p = QVector2D(poly.at(k))
		if k == poly.count() - 1:
			k = -1
		q = QVector2D(poly.at(k + 1))
		v = q - p
		u = v.normalized()
		d = QVector2D.dotProduct(u, vec - p)

		if d < 0.0:
			d = (vec - p).lengthSquared()
			if d < minDist:
				minDist = d
				minVec = p
		elif d*d > v.lengthSquared():
			d = (vec - q).lengthSquared()
			if d < minDist:
				minDist = d
				minVec = q
		else:
			u *= d
			u += p
			d = (vec - u).lengthSquared()
			if d < minDist:
				minDist = d
				minVec = u

	if minDist >= float_info.max:
		return point

	return minVec.toPointF()


def plural(func):
	def wrapper(*value, **kwargs):
		value = func(*value, **kwargs)
		return value[0] if len(value) == 1 else tuple(value)

	return wrapper


def radialPoint(center: QPointF, radius: Numeric, angle: Numeric) -> QPointF:
	"""
	Returns a point given the center, radius and angle.
	:param center: Center of circle
	:type center: QPointF
	:param radius: How far from the center
	:type radius: Numeric
	:param angle: Angle starting at 3 O'clock
	:type angle: Numeric
	:return: Point on a circle
	:rtype: QPointF
	"""
	radI = radians(angle)
	cx, cy = center.toTuple()
	x = cx + radius*cos(radI)
	y = cy + radius*sin(radI)
	return QPointF(x, y)


def point_to_degrees(center: QPointF, point: QPointF) -> Numeric:
	"""
	Returns the angle of a point in degrees.
	:param center: Center of circle
	:type center: QPointF
	:param point: Point on circle
	:type point: QPointF
	:return: Angle in degrees
	:rtype: Numeric
	"""
	rad = atan2(*(point - center).toTuple())
	return degrees(rad)


class SmartString(str):
	_title = ''
	_key = ''

	def __new__(cls, value: str, title: str = None, key: str = None, catagory: str = None):
		return str(value)

	def __init__(self, value: str, title: str = None, key: str = None, catagory: str = None):
		self._category = catagory
		self._key = key
		self._title = title
		super(SmartString, self).__init__(value)

	@property
	def title(self) -> str:
		return self._title

	@property
	def key(self) -> str:
		return self._key

	@property
	def category(self) -> str:
		return self._category


SimilarValue = namedtuple('SimilarValue', 'value, otherValue, differance')


class Period(Enum):
	Now = wu.Time.Millisecond(0)
	Realtime = Now
	Minute = wu.Time.Minute(1)
	QuarterHour = wu.Time.Hour(0.25)
	HalfHour = wu.Time.Hour(0.5)
	Hour = wu.Time.Hour(1)
	Day = wu.Time.Day(1)
	Week = wu.Time.Week(1)
	Month = wu.Time.Month(1)
	Year = wu.Time.Year(1)

	def __wrapOther(self, other):
		if isinstance(other, wu.Time):
			return other
		elif isinstance(other, (int, float)):
			return wu.Time.Second(other)
		elif isinstance(other, timedelta):
			return wu.Time.Second(other.total_seconds())
		elif isinstance(other, datetime):
			return wu.Time.Second(other.timestamp())
		else:
			return self.__class__(other)

	def __lt__(self, other):
		return self.value < self.__wrapOther(other)

	def __gt__(self, other):
		return self.value > self.__wrapOther(other)

	def __eq__(self, other):
		return self.value == self.__wrapOther(other)

	def __le__(self, other):
		return self.value <= self.__wrapOther(other)

	def __ge__(self, other):
		return self.value >= self.__wrapOther(other)

	def __ne__(self, other):
		return self.value != self.__wrapOther(other)

	def __hash__(self):
		return hash(self.value.second)

	def __str__(self):
		return self.name

	def __repr__(self):
		return self.name

	def __int__(self):
		return int(self.value.second)

	def __float__(self):
		return float(self.value.second)

	def __bool__(self):
		return float(self.value.second) != 0

	def __add__(self, other):
		return self.value + self.__wrapOther(other)

	def __radd__(self, other):
		return self.__wrapOther(other) + self.value

	def __sub__(self, other):
		return self.value - self.__wrapOther(other)

	def __rsub__(self, other):
		return self.__wrapOther(other) - self.value

	def __mul__(self, other):
		return self.value*self.__wrapOther(other)

	def __floordiv__(self, other):
		return self.value//self.__wrapOther(other)

	def __truediv__(self, other):
		return self.value/self.__wrapOther(other)

	def __mod__(self, other):
		return self.value%self.__wrapOther(other)

	def __divmod__(self, other):
		return divmod(self.value, self.__wrapOther(other))

	def __abs__(self):
		return abs(self.value.second)

	def __neg__(self):
		return -self.value

	def total_seconds(self):
		return int(self.value.second)


def boolFilter(value: Any, raiseError: bool = False) -> bool:
	if not isinstance(value, bool):
		if isinstance(value, str):
			match value.lower():
				case 'true' | 't' | '1' | 'yes' | 'y' | 'on':
					return True
				case 'false' | 'f' | '0' | 'no' | 'n' | 'off' | 'none' | 'null' | 'nil':
					return False
				case _:
					raise ValueError(f"Invalid boolean string value: {value}")
		try:
			value = bool(value)
		except ValueError:
			if raiseError:
				raise TypeError(f"Invalid boolean value: {value}")
			return False
	return value


def half(*args):
	v = tuple(map(lambda x: x/2, args))
	return v[0] if len(v) == 1 else v


def addOrdinal(n: Union[int, str]) -> str:
	"""
	Adds an ordinal to a number
	:param n: The number to add the ordinal to
	:type n: int
	:return: The number with the ordinal
	:rtype: str
	"""

	if 10 <= int(n) % 100 < 20:
		return str(n) + 'th'
	else:
		return str(n) + {1: 'st', 2: 'nd', 3: 'rd'}.get(n%10, 'th')


def strToOrdinal(s: str) -> str:
	"""
	Converts all integers in a string to their ordinal form
	:param s: The string to convert
	:type s: str
	:return: The string with all integers converted to their ordinal form
	:rtype: str
	"""
	return re.sub(r'\b(\d+)\b', lambda m: addOrdinal(int(m.group(1))), s)


def toOrdinal(n: Union[str, int]) -> str:
	"""
	Converts a number to an ordinal number
	:param n: The number to convert
	:type n: int
	:return: The ordinal number
	:rtype: str
	"""
	if isinstance(n, str):
		if not n.isdigit():
			return n
		n = int(n)
	return 'th' if 10 <= n%100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n%10, 'th')


def chainFunctions(*functions: Callable[[T_], T_]) -> Callable[[T_], T_]:
	"""
	Combines multiple functions into one with each value passed to the next function
	:param functions: The functions to combine
	:type functions: Callable
	:return: The combined function
	:rtype: Callable
	"""
	def combinedFunction(value):
		for function in functions:
			value = function(value)
		return value
	return combinedFunction


class FunctionEnumFlagMeta(ClosestMatchEnumMeta):

	class FlagFunctionDict(dict):

		def __init__(self, enum, *args, **kwargs):
			self.__enum = enum
			super().__init__(*args, **kwargs)

		@property
		def enum(self):
			enum = self.__enum
			if isinstance(enum, str | ForwardRef):
				if isinstance(enum, str):
					enum = ForwardRef(enum)
				self.__enum = enum = enum._evaluate(globals(), locals(), set())
			return enum

		def __missing__(self, key: int):
			functions = []
			for name, member in self.enum.__members__.items():
				if member.value & key:
					functions.append(self[member.value])
			if not functions:
				raise KeyError(key)
			self[key] = chainFunctions(*functions)
			return functions


	def __new__(mcs, name, bases, namespace, **kwargs):
		functions = FunctionEnumFlagMeta.FlagFunctionDict(name)
		namespace._last_values.clear()
		namespace._member_names.clear()
		for key in (k for k, v in tuple(namespace.items()) if not k.startswith('_') and callable(v)):
			func = namespace.pop(key)
			value = IntFlag._generate_next_value_(name, 1, len(functions), functions)
			functions[value] = func
			namespace[key] = value

		namespace['__functions__'] = functions

		return super().__new__(mcs, name, bases, namespace, **kwargs)


class TextFilter(IntFlag, metaclass=FunctionEnumFlagMeta):
	__functions__: Dict[int, Callable[[str], str]]
	value: int

	Ordinal = toOrdinal
	AddOrdinal = strToOrdinal
	Lower = str.lower
	Upper = str.upper
	Title = str.title
	Capitalize = str.capitalize

	def __repr__(self):
		return f'TextFilter({self.name})'

	def __call__(self, value):
		return self.__functions__[self.value](value)


def disconnectSignal(signal: Signal, slot: Callable) -> bool:
	try:
		return signal.disconnect(slot)
	except TypeError:
		pass
	except RuntimeError:
		pass
	except Exception as e:
		utilLog.warning("Error disconnecting signal", exc_info=True)
		utilLog.exception(e)
	return False


def connectSignal(signal: Signal, slot: Callable) -> bool:
	try:
		return signal.connect(slot)
	except TypeError:
		utilLog.warning('connectSignal: TypeError')
	except RuntimeError:
		utilLog.warning('connectSignal: RuntimeError')
	except Exception as e:
		utilLog.warning('connectSignal: %s', e)
		utilLog.exception(e)
	return False


def replaceSignal(newSignal: Signal, oldSignal: Signal, slot: Callable):
	disconnectSignal(oldSignal, slot)
	newSignal.connect(slot)


def sloppyIsinstance(obj, *args):
	# return any(isinstance(obj, arg) for arg in args)
	names = {cls.__name__.split('.')[-1] for cls in obj.__class__.mro()}
	classes = set()
	for arg in args:
		if not isinstance(arg, type):
			arg = type(arg)
		classes.add(arg.__name__.split('.')[-1])
	return bool(names.intersection(classes))


def clamp(value: Numeric, minimum: Numeric, maximum: Numeric, key: Callable = None) -> Numeric:
	"""
	Clamps a value between a minimum and maximum value.
	:param value: The value to clamp.
	:type value: float
	:param minimum: The minimum value.
	:type minimum: float
	:param maximum: The maximum value.
	:type maximum: float
	:return: The clamped value.
	:rtype: float
	"""
	return sorted([value, minimum, maximum], key=key)[1]


class DateKey(datetime):

	def __new__(cls, value, roundedTo: timedelta = None, *args, **kwargs):
		if roundedTo is not None:
			if isinstance(roundedTo, Period):
				roundedTo = roundedTo.value
			method = int if roundedTo.total_seconds() >= 3600 else round
			value = roundToPeriod(value, roundedTo, method=method)
		return datetime.__new__(cls, year=value.year, month=value.month, day=value.day, hour=value.hour, minute=value.minute, second=value.second, tzinfo=value.tzinfo, *args, **kwargs)

	def __init__(self, value: Union[datetime, int, str], roundedTo: timedelta = None, *args, **kwargs):
		if isinstance(roundedTo, Period):
			roundedTo = roundedTo.value
		self.__roundedTo = roundedTo
		if isinstance(value, str):
			value = int(value)
		if isinstance(value, int):
			value = datetime.fromtimestamp(value, tz=LOCAL_TIMEZONE)
		super(DateKey, self).__init__()

	def __repr__(self):
		delta: timedelta = self - datetime.now(tz=self.tzinfo)
		a: wu.Time = wu.Time.Second(int(delta.total_seconds()))
		return f"{'+' if a.hour > 0 else ''}{a.hour}"

	def __str__(self):
		return self.__repr__()

	def __len__(self):
		return 1

	def __hash__(self):
		return super().__hash__()

	def __eq__(self, other):
		return super().__eq__(other)

	def __ne__(self, other):
		return super().__ne__(other)

	def __getComparable(self, other):
		if isinstance(other, datetime):
			return other
		if isinstance(other, int):
			return timedelta(seconds=other)
		if hasattr(other, 'value') and isinstance(other.value, (datetime, timedelta)):
			return other.value
		if hasattr(other, 'value') and isinstance(other.value, int):
			return timedelta(seconds=other.value)
		if hasattr(other, 'timestamp') and other.timestamp is not None:
			return other.timestamp

	def __add__(self, other):
		other = self.__getComparable(other)
		return DateKey(value=super().__add__(other), roundedTo=self.__roundedTo)

	def __radd__(self, other):
		other = self.__getComparable(other)
		return DateKey(value=super().__radd__(other), roundedTo=self.__roundedTo)

	def __iadd__(self, other):
		other = self.__getComparable(other)
		value = DateKey(value=super().__add__(other), roundedTo=self.__roundedTo)
		self.__dict__.update(value.__dict__)

	def __sub__(self, other):
		other = self.__getComparable(other)
		value = super().__sub__(other)
		return DateKey(value=value, roundedTo=self.__roundedTo)

	def __rsub__(self, other):
		other = self.__getComparable(other)
		return DateKey(value=super().__rsub__(other), roundedTo=self.__roundedTo)

	def __isub__(self, other):
		value = DateKey(value=super().__sub__(other), roundedTo=self.__roundedTo)
		self.__dict__.update(value.__dict__)

	def __lt__(self, other):
		other = self.__getComparable(other)
		return super().__lt__(other)

	def __le__(self, other):
		other = self.__getComparable(other)
		return super().__le__(other)

	def __gt__(self, other):
		other = self.__getComparable(other)
		return super().__gt__(other)

	def __ge__(self, other):
		other = self.__getComparable(other)
		return super().__ge__(other)


def roundToPeriod(value: datetime, period: timedelta, method: Callable = round) -> datetime:
	tz = value.tzinfo
	if period is None:
		return value
	if isinstance(period, (timedelta, Period)):
		seconds = period.total_seconds()
	elif isinstance(period, int):
		seconds = period
		period = timedelta(seconds=seconds)
	elif isinstance(period, (str, float)):
		seconds = int(period)
		period = timedelta(seconds=seconds)
	else:
		raise TypeError(f'period must be a timedelta, int, str or float, not {type(period)}')
	if period >= timedelta(days=1):
		if tz is not None and period == timedelta(days=1) and method in (int, round):
			# One day starts at the value's own local midnight, not at UTC midnight:
			# flooring in UTC made a daily forecast switch to tomorrow's high/low at 7 pm Eastern.
			midnight = value.replace(hour=0, minute=0, second=0, microsecond=0)
			if method is round and value.hour >= 12:
				return (midnight + timedelta(hours=36)).replace(hour=0)
			return midnight
		return datetime.utcfromtimestamp((method(value.timestamp()/seconds))*seconds).astimezone(tz)
	return datetime.fromtimestamp((method(value.timestamp()/seconds)*seconds)).astimezone(tz)


def floorToPeriod(value: datetime, period: timedelta) -> datetime:
	return roundToPeriod(value, period, method=int)


def isSorted(iterable: Iterable, key: Callable = None, reverse: bool = False) -> bool:
	"""
	Checks if an iterable is sorted.
	:param iterable: The iterable to check.
	:type iterable: Iterable
	:param key: The key to sort by.
	:type key: Callable
	:param reverse: Whether to reverse the sort.
	:type reverse: bool
	:return: Whether the iterable is sorted.
	:rtype: bool
	"""
	if key is None:
		key = lambda x: x
	if reverse:
		return all(key(a) >= key(b) for a, b in zip(iterable, iterable[1:]))
	return all(key(a) <= key(b) for a, b in zip(iterable, iterable[1:]))


def UTC():
	return datetime.utcnow().replace(tzinfo=timezone.utc)


def timestampToTimezone(timestamp: int, tz: str = timezone.utc) -> datetime:
	return datetime.fromtimestamp(timestamp, tz=tz)


def datetimeDiff(a, b) -> timedelta:
	return timedelta(seconds=abs(a.timestamp() - b.timestamp()))


def filterInstance(instance: object, filterType: Type) -> Optional[object]:
	if isinstance(instance, filterType):
		return instance
	return None




class InfixModifier:
	def __init__(self, function):
		self.function = function

	def __or__(self, other):
		return self.function(other)

	def __ror__(self, other):
		return self.function(other)

	def __call__(self, value):
		return self.function(value)

	def __matmul__(self, other):
		return self.function(other)

	def __rmatmul__(self, other):
		return self.function(other)

	def __enter__(self):
		return self

	def __exit__(self, exc_type, exc_value, traceback):
		pass




def atomizeString(var: str | list[str], itemFilter: Callable = None) -> List[str]:
	"""
	Splits a string into a list of words.
	:param var: The string to split.
	:type var: str
	:return: The list of words.
	:rtype: List[str]
	"""
	if isinstance(var, (tuple, list)):
		var = ' '.join(var)
	# TODO: Improve so that it breaks up on numbers.
	var = re.findall(r'((?=[A-Z_\d]?)[A-Z\d]?[A-Za-z\d][a-z\d]+)', var)
	if itemFilter is not None:
		var = [itemFilter(i) for i in var]
	return var


def camelCase(value: List[str] | str, titleCase=True, itemFilter: Callable = None) -> str:
	"""
	Converts a list of words into a camel case string.
	:param value: The list of words to convert.
	:type value: List[str]
	:param titleCase: Whether to capitalize the first letter of the first word.
	:type titleCase: bool
	:return: The camel case string.
	:rtype: str
	"""
	value = atomizeString(value)
	value = [i.lower().title() for i in value]
	if not titleCase:
		value[0] = value[0].lower()
	value = ''.join(value)
	if itemFilter is not None:
		value = itemFilter(value)
	return value


def joinCase(value: Sequence[str] | str, joiner: str | List[str] = ' ', valueFilter: Callable = None, itemFilter: Callable = None) -> str | List[str]:
	"""
	Converts a list or string of words into a new case joined by string.
	:param value: The list of words to convert.
	:type value: List[str]
	:param joiner: The string to join the words with.
	:type joiner: str
	:return: The snake case string.
	:rtype: str
	"""
	value = atomizeString(value, itemFilter)
	if isinstance(joiner, (list, tuple)):
		val = [joinCase(value, joiner=j, valueFilter=valueFilter) for j in joiner]
		return list(unwrap(val))
	value = joiner.join(value)
	if valueFilter is not None:
		value = valueFilter(value)
	return value


TitleCamelCase = InfixModifier(camelCase)
isa = Infix(lambda x, y: (isinstance(x, y) and x))
isnot = Infix(lambda x, y: not isinstance(x, y) and x)
hasEx = Infix(lambda x, y: hasattr(x, y) and getattr(x, y))


def mostCommonClass(iterable: Iterable) -> Type:
	"""
	Returns the most common class in an iterable object.
	:param iterable: The iterable to check.
	:type iterable: Iterable
	:return: The most common class.
	:rtype: Type
	"""
	classes = [type(i) for i in iterable]
	if len(set(classes)) == 1:
		return classes.pop()
	return max(classes, key=lambda x: classes.count(x))


def abbreviatedIterable(iterable: Iterable, maxLength: int = 5) -> str:
	iterable = list(iterable)
	if len(iterable) > maxLength:
		return f'{", ".join(str(i) for i in iterable[:maxLength - 1])} ... {iterable[-1]}'
	return f'{", ".join(str(i) for i in iterable)}'


def toLiteral(value: Any) -> Union[int, float, str, datetime, timedelta, time, date, bool]:
	while hasattr(value, 'value'):
		value = value.value
	if len(type(value).mro()) <= 3:
		return value
	elif isinstance(value, Measurement):
		return value
	typ = tuple({*type(value).mro()}.intersection((int, float, str, datetime, timedelta, time, date, bool)))
	if len(typ) == 1:
		return typ[0](value)
	for parentClass in type(value).mro()[1::-1]:
		utilLog.critical(f'Using the very intensive part of toLiteral function for value {value} of type {type(value)}.  Find a way to avoid this!')
		try:
			return parentClass(value)
		except TypeError:
			pass
	else:
		return value


def now() -> datetime:
	"""Returns the current time as a timezone aware datetime object."""
	return datetime.now().astimezone()


class Now(datetime):
	__instance = None
	"""A Singleton class that returns the current time as a timezone aware datetime object."""

	def __new__(cls):
		if cls.__instance is None:
			cls.__instance = super(Now, cls).__new__(cls, 1970, 1, 1, 0, 0, 0, 0, tzinfo=timezone.utc)
		return cls.__instance

	@classmethod
	def new_instance(cls: Type[Self]) -> 'Now':
		return super(Now, cls).__new__(cls, 1970, 1, 1, 0, 0, 0, 0, tzinfo=timezone.utc)

	def __eq__(self, other):
		return self.now() == other

	def __ne__(self, other):
		return self.now() != other

	def __lt__(self, other):
		return self.now() < other

	def __le__(self, other):
		return self.now() <= other

	def __gt__(self, other):
		return self.now() > other

	def __ge__(self, other):
		return self.now() >= other

	def __hash__(self):
		return hash(round(Now.now().timestamp()))

	def __str__(self):
		return str(self.now())

	def __repr__(self):
		return repr(self.now())

	def __add__(self, other):
		return self.now() + other

	def __sub__(self, other):
		return self.now() - other

	def __rsub__(self, other):
		return other - self.now()

	def __int__(self):
		return int(self.now().timestamp())

	def __float__(self):
		return float(self.now().timestamp())

	@classmethod
	def now(cls, **kwargs):
		return datetime.now(**kwargs).astimezone()

	def __getattr__(self, item):
		if item == 'now':
			return super().__getattribute__(item)
		return getattr(self.now(), item)


class NowOffset(Now):
	__offset_instances: Dict[timedelta, 'NowOffset'] = {}

	def __new__(cls, offset: timedelta):
		if not isinstance(offset, timedelta):
			offset = timedelta(seconds=offset)
		if (offset_now := cls.__offset_instances.get(offset, None)) is None:
			return offset_now
		cls.__offset_instances[offset] = super(NowOffset, cls).__new__(cls)
		return cls.__offset_instances[offset]

	def __init__(self, offset: timedelta):
		if isinstance(offset, int | float):
			offset = timedelta(seconds=round(offset))
		self.__offset = offset

	def __hash__(self):
		return hash(round(Now.now().timestamp())) + hash(self.__offset)

	def now(self, **kwargs):
		return roundToPeriod(datetime.now(**kwargs) + self.__offset, period=timedelta(seconds=15)).astimezone()

	@property
	def offset(self) -> timedelta:
		return self.__offset

	@classmethod
	def new_instance_offset(cls: Type[Self], offset: timedelta) -> 'NowOffset':
		instance = cls.new_instance()
		instance.__offset = offset
		return instance




@lru_cache(maxsize=128)
def genAltVarNames(varName: str) -> Iterable[str]:
	camel = camelCase(varName)
	screamingCamel = camel.upper()
	joinedCase = joinCase(varName, joiner=['_', '-', '.'], valueFilter=lambda x: x.lower())
	titleJoinedCase = joinCase(varName, joiner=['_', '-', '.'], valueFilter=lambda x: x.title())
	screamingJoinedCase = joinCase(varName, joiner=['_', '-', '.'], valueFilter=lambda x: x.upper())
	arr = [varName, camel, screamingCamel, joinedCase, titleJoinedCase, screamingJoinedCase]
	result = unwrap(arr)
	return result


def unwrap(arr: List[str | List[str]]) -> Set[str]:
	result = set()
	for i in arr:
		if isinstance(i, str):
			result.add(i)
		else:
			result.update(i)
	return result




operators = [getattr(__operator, op) for op in dir(__operator) if not op.startswith('__')]
operatorList = [
	(__operator.add, ('+',)),
	(__operator.sub, ('-',)),
	(__operator.mul, ('*', '×', 'x', 'X')),
	(__operator.truediv, ('/', '÷')),
	(__operator.floordiv, ('//', '÷')),
	(__operator.mod, ('mod', '%')),
	(__operator.pow, ('^', '**')),
	(__operator.lshift, ('<<',)),
	(__operator.rshift, ('>>',)),
	(__operator.and_, ('&', '∧', 'and')),
	(__operator.or_, ('|', '∨', 'or')),
	(__operator.xor, ('^', '⊕', 'xor')),
	(__operator.neg, ('-', 'neg')),
	(__operator.pos, ('+', 'pos')),
	(__operator.invert, ('~', '¬', 'invert')),
	(__operator.lt, ('<', 'lt', 'min', 'minimum')),
	(__operator.le, ('<=', '≤', 'le', 'min=', 'minimum=')),
	(__operator.eq, ('==', '=', 'eq', 'equal', 'equals')),
	(__operator.ne, ('!=', '≠', '<>', 'ne', 'neq', 'not equal', 'not equals')),
	(__operator.ge, ('>=', '≥', 'ge', 'max=', 'maximum=')),
	(__operator.gt, ('>', 'gt', 'max', 'maximum')),
	(__operator.is_, ('is', 'is_', 'is a', 'is an', 'is_a', 'is_an', 'isA', 'isAn', 'isinstance')),
	(__operator.is_not, ('is not', 'is_not', 'is not a', 'is not an', 'is_not_a', 'is_not_an', 'isNot', 'isNotA', 'isNotAn', 'isnot', 'isnotA', 'isnotAn', 'not idinstance')),
	(__operator.contains, ('in', 'contains', 'range')),
]
operatorDict = {**{name: op for op, names in operatorList for name in names}, **{func: names[0] for func, names in operatorList}}


def getOrSet(d: dict, key: Hashable, value: Any, *args, **kwargs) -> Any:
	if key in d:
		return d[key]

	match value:
		case int() | float() | str() | bool() | list() | tuple() | dict() | set() | NoneType():
			pass
		case GeneratorType(value):
			value = list(value)
		case [FunctionType() as _value, valueKwargs, valueArgs]:
			value = _value(*valueArgs, **valueKwargs)
		case FunctionType():
			value = value(*args, **kwargs)
		case [FunctionType() as _value, tuple(valueArgs) | list(valueArgs)]:
			value = _value(*valueArgs)
		case [FunctionType() as _value, dict(valueKwargs)]:
			value = _value(**valueKwargs)

	d[key] = value
	return value


def getOr(d: dict, *keys: Hashable, default: Any = Unset, expectedType: Type = Any) -> Any:
	for key in keys:
		if key in d and isinstance(d[key], expectedType):
			return d[key]
	if default is not Unset:
		return default
	raise KeyError(f'{keys} not found in {d}')


def hasState(obj):
	return 'state' in dir(obj) and getattr(obj, 'savable', False)




def recursiveDictUpdate(d: dict, u: dict, copy: bool = True) -> dict:
	if copy:
		d = dict(d)
	for k, v in u.items():
		if isinstance(v, dict):
			d[k] = recursiveDictUpdate(d.get(k, {}), v)
		else:
			d[k] = v
	return d






def deepCopy(d: dict) -> dict:
	return recursiveDictUpdate(dict(), d, copy=False)




class ScaleFloatMeta(type):

	def __instancecheck__(self, instance):
		return isinstance(instance, float | int) and 0 <= instance <= 1

	def __subclasscheck__(self, subclass):
		return issubclass(subclass, float | int)


class ScaleFloat(metaclass=ScaleFloatMeta):

	def __new__(cls, value):
		value = sorted((value, 0, 1))[1]
		return super().__new__(cls, value)


def __scoreState(a, b):
	return SequenceMatcher(lambda x: x == " ", str(a).casefold(), str(b).casefold()).ratio()


def scoreNumber(n1, n2):
	""" calculates a similarity score between 2 numbers """
	return 1 - abs(n1 - n2)/(n1 + n2)


def scoreDict(a, b):
	sharedKeys = set(a.keys()) & set(b.keys())
	score = 0
	for key in sharedKeys:
		aValue = a[key]
		bValue = b[key]
		if isinstance(aValue, type(bValue)):
			match aValue:
				case dict():
					score += scoreDict(aValue, bValue)
				case bool():
					score += int(aValue == bValue)
				case int() | float():
					score += scoreNumber(aValue, bValue)

	return score




def mostSimilarDict(ref: dict, choices: Iterable[dict], sharedKeysOnly: bool = True, cuttoff: float = 0.0) -> Tuple[int, dict]:
	"""
	Find the most similar dict in choices to reference.
	:param ref: The reference dict.
	:param choices: The choices to compare against.
	:return: The index of the most similar dict, and the dict itself.
	"""
	if sharedKeysOnly:
		choices = [{k: v for k, v in choice.items() if k in ref} if isinstance(choice, Mapping) else choice for choice in choices]
	scores = [(i, choice, score) for i, choice in enumerate(choices) if (score := __scoreState(ref, choice)) >= cuttoff]
	return max(scores, key=lambda x: x[2])[:2]




class del_action_cached_property(cached_property):
	_fdel: Callable[[Any], None] = None

	def fdel(self, func):
		self._fdel = func
		return self

	def __delete__(self, instance):
		if self._fdel is not None:
			self._fdel(instance)
		instance.__dict__.pop(self.attrname, None)


@lru_cache(maxsize=128)
def attr_is_cached_property(cls: Type, attr: str) -> bool:
	return isinstance(getattr(cls, attr, None), cached_property)


def attr_is_cached(obj: object, attr: str) -> bool:
	return attr_is_cached_property(type(obj), attr) and attr in obj.__dict__


def named_partial(func: Callable, *args, func_name: str = None, **kwargs) -> Callable:
	"""Create a partial function with a name."""
	try:
		func_name = func_name or func.__name__
	except AttributeError:
		pass
	func_name = func_name or 'unknown_function'
	partial_ = partial(func, *args, **kwargs)
	partial_.__name__ = func_name
	return partial_


def split(a, n):
	k, m = divmod(len(a), n)
	return (a[i*k+min(i, m):(i+1)*k+min(i+1, m)] for i in range(n))


T = TypeVar("T")












def get_sub_attr(obj: Any, attr: str, default: Any = Unset) -> Any:
	try:
		return eval(f'obj.{attr}', __locals={'obj': obj})
	except Exception as e:
		if default is not Unset:
			return default
		raise e




def thread_safe(func):

	@wraps(func)
	def wrapper(self, *args, **kwargs):
		return func(self, *args, **kwargs)

	return wrapper


_appNapActivity = None
_NS_ACTIVITY_LATENCY_CRITICAL = 0xFF00000000  # NSActivityLatencyCritical (NSProcessInfo.h); not every pyobjc exports it


def preventAppNap() -> None:
	"""macOS-only, best-effort: opts this process out of App Nap.

	App Nap throttles a background/unfocused GUI process's timers (this
	app's own clock display, and separately the wire reconnect backoff in
	lib/wire/remote.py) down to multi-minute coalesced wake bursts - this is
	a per-process, per-app decision macOS makes independently of system
	sleep/display-sleep settings, confirmed live over a real overnight run
	where both frontend and backend were affected identically despite the
	system being configured to never sleep. `caffeinate`/preventing system
	sleep (the roadmap's older "keep-awake" idea) does not fix this - it's
	the wrong mechanism for App Nap specifically.

	`NSProcessInfo.beginActivityWithOptions_reason_` returns a token that
	must be kept alive for as long as the exemption should last; stored at
	module scope (never releases it) since this app always wants to run at
	full timer fidelity for its whole lifetime, not just for a scoped
	operation. Call once, at startup, from both the frontend and the
	standalone backend.
	"""
	global _appNapActivity
	if _appNapActivity is not None or _platform != 'darwin':
		return
	try:
		from Foundation import NSActivityIdleSystemSleepDisabled, NSActivityUserInitiated, NSProcessInfo
	except ImportError:
		# pyobjc's Foundation bindings aren't guaranteed (currently pulled in
		# transitively via bleak's macOS CoreBluetooth backend) - degrade to
		# a no-op rather than adding a hard new dependency for this.
		return
	# LatencyCritical asks macOS not to coalesce this process's timers, which it otherwise does even
	# for a frontmost app (an 8 ms Qt timer fired every ~44 ms on an M2 Pro): animations are timer driven.
	_appNapActivity = NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
		NSActivityUserInitiated | NSActivityIdleSystemSleepDisabled | _NS_ACTIVITY_LATENCY_CRITICAL,
		'LevityDash must stay fully responsive as an always-on ambient display',
	)


def mainThread() -> QThread:
	"""The Qt main thread, asked of the application each time.

	Not `LevityDashboard.main_thread`: PySide ties the wrapper `obj.thread()` returns to `obj`, so when a
	QObject that was asked for its thread (`startTimerSafe` does) is freed, the shared wrapper is invalidated
	and the next `moveToThread` raises "Internal C++ object (QThread) already deleted". A fresh call makes a new wrapper.
	"""
	return QtCore.QCoreApplication.instance().thread()


def startTimerSafe(timer: QTimer, msec: int = None):
	"""
	Start a QTimer from any thread.

	QTimer.start silently fails (with only a console warning) when called from
	a thread other than the timer's owner; data updates delivered on plugin
	worker threads must queue the start onto the timer's thread instead.
	Passing msec uses the start(int) slot, which also sets the interval.
	"""
	if QThread.currentThread() is timer.thread():
		timer.start() if msec is None else timer.start(msec)
	elif msec is None:
		QtCore.QMetaObject.invokeMethod(timer, 'start', Qt.ConnectionType.QueuedConnection)
	else:
		QtCore.QMetaObject.invokeMethod(
			timer, 'start', Qt.ConnectionType.QueuedConnection, QtCore.Q_ARG(int, msec)
		)


def stopTimerSafe(timer: QTimer):
	"""Stop a QTimer from any thread. See startTimerSafe."""
	if QThread.currentThread() is timer.thread():
		timer.stop()
	else:
		QtCore.QMetaObject.invokeMethod(timer, 'stop', Qt.ConnectionType.QueuedConnection)


class _MainThreadCall(QtCore.QObject):
	"""Queues a callable onto the main thread's event loop.

	QTimer.singleShot creates a QTimer on the calling thread, which fails
	when called from a plugin worker thread.  This dispatches the callback
	onto the main thread first so the timer is created there.
	"""

	_invokeRequested = Signal(object)

	def __init__(self):
		super().__init__()
		self._invokeRequested.connect(self._on_invoke, Qt.ConnectionType.QueuedConnection)

	@Slot(object)
	def _on_invoke(self, callback: Callable):
		callback()

	def invoke(self, callback: Callable):
		self._invokeRequested.emit(callback)


_mainThreadCall = _MainThreadCall()


def singleShotSafe(msec: int, callback: Callable):
	"""Call QTimer.singleShot from any thread.

	QTimer.singleShot creates a QTimer on the calling thread, which fails with
	"QBasicTimer::start: Timers cannot be started from another thread" when
	called from a plugin worker thread with no Qt event loop.  This marshals
	the call to the main thread where the timer is created and serviced.
	"""
	app = QtCore.QCoreApplication.instance()
	if app is not None and QThread.currentThread() is app.thread():
		QTimer.singleShot(msec, callback)
		return
	if app is None:
		QTimer.singleShot(msec, callback)
		return

	def _on_main():
		QTimer.singleShot(msec, callback)

	_mainThreadCall.invoke(_on_main)


def isMainThread() -> bool:
	"""True on the GUI thread (or before there is an application)."""
	app = QtCore.QCoreApplication.instance()
	return app is None or QThread.currentThread() is app.thread()


def callOnMainThread(callback: Callable) -> bool:
	"""Run ``callback`` on the GUI thread.

	Called from the GUI thread it runs at once and returns True. From any other
	thread it is queued onto the GUI thread and this returns False, so the
	caller must not rely on the result. Scene items (and anything that adds or
	removes them) may only be touched from the GUI thread; a worker that does so
	corrupts Qt's heap and aborts the process, usually far from the cause.
	"""
	if isMainThread():
		callback()
		return True
	_mainThreadCall.invoke(callback)
	return False


class WorkerSignals(QtCore.QObject):
	finished = QtCore.Signal()
	error = QtCore.Signal(tuple)
	result = QtCore.Signal(object)
	progress = QtCore.Signal(int)


class _BaseWorker:

	class Status(Enum):
		Idle = 0
		Queued = 1
		Running = 2
		Finished = 3
		Canceled = 4
		Failed = 5

		@property
		def is_active(self) -> bool:
			return 0 < self._value_ < 3

	signals: WorkerSignals
	status: Status = Status.Idle


class Worker(Generic[Self], _BaseWorker, QtCore.QRunnable):

	_pool: 'Pool' = None
	args: Tuple[Any, ...]
	kwargs: Dict[str, Any]

	_direct: bool = False

	_on_finish: List[Callable[[], None]]
	_on_result: List[Callable[[Any], None]]
	on_error: Callable[[Exception], None] = None
	on_progress: Callable[[int | float], None] = None

	_debug: bool = False
	current_thread: Callable[[], QThread] = QThread.currentThread

	@staticmethod
	def describe(_fn: Callable) -> str:
		"""A worker's callable, named without formatting its owner.

		``repr(fn)`` on a bound method formats ``fn.__self__``, and for every
		graph render worker that is a live scene item: rich's repr of one walks
		its geometry, rebuilds the figure's transform and builds the axis
		metadata (a QObject holding a QTimer) - on the worker thread, where
		that timer can never fire and where destroying it later on the GUI
		thread warns "Timers cannot be stopped from another thread". A name is
		all the log line needs, and it is safe to build on any thread.
		"""
		owner = getattr(_fn, '__self__', None)
		name = getattr(_fn, '__qualname__', None) or getattr(_fn, '__name__', None)
		if name is None:
			return type(_fn).__name__
		return f'{type(owner).__name__}.{name}' if owner is not None else name

	def __init__(self: Self, fn, *args, **kwargs):
		super().__init__()
		self.status = Worker.Status.Idle
		self.fn = fn
		self.args = args
		self.kwargs = kwargs
		self.signals = WorkerSignals()
		self.signals.moveToThread(mainThread())

	def __rich_repr__(self):
		yield 'status', self.status.name
		yield 'fn', self.fn
		if self.args:
			yield 'args', self.args
		if self.kwargs:
			yield 'kwargs', self.kwargs
		if p := getattr(self, 'pool', None):
			yield 'pool', p

	def __copy__(self: Self) -> Self:
		clone = Worker.create_worker(self.fn, *self.args, **self.kwargs)
		clone.setAutoDelete(self.autoDelete())
		return clone

	@cached_property
	def _on_finish(self) -> List[Callable[[], None]]:
		return []

	def on_finish(self):
		for func in self._on_finish:
			self.pool.run_threaded_process(func)

	@cached_property
	def _on_result(self) -> List[Callable[[Any], None]]:
		return []

	def on_result(self, result):
		for func in self._on_result:
			func(result)

	@classmethod
	def new_immortal_worker(cls, func: Callable, *args, **kwargs) -> 'Worker':
		worker = cls(func, *args, **kwargs)
		worker.setAutoDelete(False)
		return worker

	@property
	def pool(self) -> 'Pool':
		return self._pool or Pool.globalInstance()

	@pool.setter
	def pool(self, pool: 'Pool'):
		self._pool = pool

	def start(self, priority: int = None):
		if priority is not None:
			args = self, priority
		else:
			try:
				args = self, self.priority
			except AttributeError:
				args = self,
		pool = self.pool
		pool.start(*args)

	@Slot()
	def run(self):
		self.status = Worker.Status.Running
		"""Initialise the runner function with passed args, kwargs."""
		utilLog.verbose(f'Running {self.describe(self.fn)} in thread: {self.current_thread()}', verbosity=5)
		# if QApplication.instance().thread() is self.signals.thread():
		# 	self.signals.moveToThread(QApplication.instance().thread())
		try:
			result = self.fn(
				*self.args, **self.kwargs,
			)
			# no QApplication.sync() here: it blocks this pool thread until the GUI thread has run, but PySide keeps the GIL while it
			# blocks and the GUI thread needs the GIL to run any Python (an event filter), so the whole app froze at 0% CPU
			self.current_thread().yieldCurrentThread()
		except Exception as e:
			self.status = Worker.Status.Failed
			print_exc()
			exec_type, value = exc_info()[:2]
			if self._direct and self.on_error:
				self.on_error(e)
			else:
				self.signals.error.emit((exec_type, value, format_exc()))
			utilLog.error(f'Error running {self.fn.__name__}')
			utilLog.exception(e)
		else:
			self.status = Worker.Status.Finished
			if self._direct and self.on_result:
				self.on_result(result)
			else:
				self.signals.result.emit(result)
		finally:
			if self._direct and self._on_finish:
				self.on_finish()
			else:
				signals = self.signals
				signals.moveToThread(mainThread())
				signals.finished.emit()
			utilLog.verbose(f'Finished {self.describe(self.fn)} in thread', verbosity=5)

	def cancel(self):
		if self.status is Worker.Status.Running:
			try:
				self.pool.cancel(self)
				self.status = Worker.Status.Canceled
			except RuntimeError:
				pass
			except AttributeError:
				pass
			except Exception as e:
				utilLog.exception(e)

	@classmethod
	def create_worker(
		cls: Type[Self],

		func: Callable | Awaitable,
		*args,
		func_kwargs: Dict[str, Any] = None,

		on_finish: Callable[[], None] = None,
		on_result: Callable[[T], Any] = None,
		on_error: Callable[[Exception], Any] = None,

		immortal: bool = False,
		**kwargs: Dict[str, Any],

	) -> Self:
		func_kwargs = func_kwargs or {}
		func_kwargs.update(kwargs)
		worker = cls(func, *args, **func_kwargs)
		worker.setAutoDelete(not immortal)

		if on_finish is not None:
			worker._on_finish.append(on_finish)
			connectSignal(worker.signals.finished, on_finish)

		if on_result is not None:
			worker._on_result.append(on_result)
			connectSignal(worker.signals.result, on_result)

		if on_error is not None:
			worker.on_error = on_error
			connectSignal(worker.signals.error, on_error)

		return worker

	def link_worker(self, worker: 'Worker'):
		connectSignal(worker.signals.finished, self.start)
		return worker

	def link_worker_result(
		self,
		worker: 'Worker' = None,
		arg_index: int = None,
		kwarg_name: str = None,
		pre_func: Callable[['Worker', Any], 'Worker'] = None,
		inplace: bool = True,
		priority: int = None,
	):

		if not inplace:
			worker = worker.__copy__()

		def _on_result(result, worker_: 'Worker' = None):
			if pre_func is not None:
				pre_func(worker_, result)
			elif arg_index is not None:
				worker_args = getfullargspec(worker.fn).args
				try:
					worker_args[arg_index] = result
				except IndexError:
					worker_args.append(result)
				worker_.args = *worker_args,
			elif kwarg_name is not None:
				worker_.kwargs[kwarg_name] = result
			else:
				if isinstance(result, str):
					result = result,
				worker_.args = result,
			self.current_thread().yieldCurrentThread()
			QTimer.singleShot(100, lambda: worker_.start(priority=priority))

		connectSignal(self.signals.result, partial(_on_result, worker_=worker))
		return worker

	@cached_property
	def handoff_delay(self):
		return QTimer(singleShot=True, interval=100)


@rich_repr
class PluginThread(Thread):
	"""PluginThread"""

	plugin: 'Plugin'

	def __init__(self, plugin: 'Plugin'):
		super().__init__()
		self.signals = WorkerSignals()
		self.plugin = plugin
		self._target = plugin.start

_PoolTypeVar: TypeAlias = TypeVar('_PoolTypeVar', bound='_BasePool')


class _BasePool:

	worker_class: ClassVar[Type[Worker|PluginThread]]
	__instances__: ClassVar[List[_PoolTypeVar]]
	__global_instance: ClassVar[_PoolTypeVar]

	def __init_subclass__(cls):
		cls.__instances__ = []

	def __new__(cls, *args, **kwargs):
		instance = super().__new__(cls)
		cls.__instances__.append(instance)
		return instance

	@classmethod
	def globalInstance(cls) -> _PoolTypeVar:
		try:
			instance = cls.__global_instance
			try:
				instance.activeThreadCount()
			except RuntimeError:
				del cls.__global_instance
				del instance
				raise AttributeError
		except AttributeError:
			instance = cls.__global_instance = cls()

		return instance


class Pool(_BasePool, QtCore.QThreadPool):

	worker_class: ClassVar[Type[Worker]] = Worker

	@classmethod
	def shutdown_all(cls):
		utilLog.info(f"Shutting down {len(cls.__instances__)} thread pools")
		for instance in cls.__instances__:
			instance.shutdown()

	def shutdown(self):
		self.clear()
		self.waitForDone(1000)
		if self.activeThreadCount():
			utilLog.warning(f"Pool still has {self.activeThreadCount()} active threads after waiting 500ms")
			self.thread().quit()

	def run_threaded_process(
		self,
		func: Callable | Awaitable,
		*args,
		func_kwargs: dict = None,
		on_finish: Callable[[], None] | Worker = None,
		on_result: Callable[[T], Any] | Worker = None,
		on_error: Callable[[Exception], Any] | Worker = None,
		priority: int = 3,
		immortal: bool = False,
		direct: bool = False,
		**kwargs: Dict[str, Any]
	) -> Worker:
		"""Execute a function in the background with a worker"""

		worker = self.prepare_worker(
			func,
			*args,
			func_kwargs=func_kwargs,
			on_finish=on_finish,
			on_result=on_result,
			on_error=on_error,
			immortal=immortal,
			direct=direct,
			**kwargs
		)

		self.start(worker, priority)
		worker.current_thread().yieldCurrentThread()

		return worker

	run_in_thread = run_threaded_process

	def prepare_worker(
		self,
		func: Callable | Awaitable,
		*args,
		func_kwargs: dict = None,
		on_finish: Callable[[], None] | Worker = None,
		on_result: Callable[[T], Any] | Worker = None,
		on_error: Callable[[Exception], Any] | Worker = None,
		immortal: bool = False,
		direct: bool = False,
		**kwargs: Dict[str, Any]
	) -> Worker:
		"""Create a worker without running it"""
		worker = self.worker_class.create_worker(
			func,
			*args,
			func_kwargs=func_kwargs,
			on_finish=on_finish,
			on_result=on_result,
			on_error=on_error,
			immortal=immortal,
			**kwargs
		)
		worker.pool = self

		if direct:
			worker._direct = True

		return worker

	def try_run_threaded_process(
		self,
		func: Callable | Awaitable,
		*args,
		func_kwargs: dict = None,
		on_finish: Callable[[], None] | Coroutine = None,
		on_result: Callable[[T], Any] | Coroutine = None,
		on_error: Callable[[Exception], Any] | Coroutine = None,
		immortal: bool = False,
		max_wait: int = -1,
		**kwargs: Dict[str, Any]
	) -> Worker | bool:

		worker = self.worker_class.create_worker(
			func,
			*args,
			func_kwargs=func_kwargs,
			on_finish=on_finish,
			on_result=on_result,
			on_error=on_error,
			immortal=immortal,
			**kwargs
		)
		worker.pool = self

		if self.tryStart(worker):
			return worker
		elif max_wait > 0 and (self.waitForDone(max_wait) | (worker := self.tryStart(worker))):
			return worker
		return False

	def start(self, runnable: Worker, priority: int = 3):
		runnable.pool = self
		try:
			runnable.status = Worker.Status.Queued
		except Exception:
			pass
		super().start(runnable, priority)

	def run_with_worker(self, worker: Worker, callback: Callable = None) -> Worker:
		"""Execute a function in the background with a worker"""
		self.start(worker)
		worker.signals.result.connect(callback)
		return worker

	def start_workers(self, *workers: Worker, priority: int = 3):
		for worker in workers:
			self.start(worker, priority)


pool = Pool()
threadPool: Pool = pool
pool.setMaxThreadCount(50)
LevityDashboard.main_thread_pool = pool
run_in_thread = pool.run_threaded_process


class PluginPool(_BasePool, ThreadPool):

	worker_class: ClassVar[Type[PluginThread]] = PluginThread


def in_thread(func, priority=3):
	"""Decorator to run a function in a background thread"""

	@wraps(func)
	def wrapper(*args, **kwargs):
		return run_in_thread(func, *args, **kwargs, priority=priority)

	return wrapper


def parse_bool(value: str | int) -> bool | None:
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


def pseudo_bound_method(instance: Any = None, func: Callable = None) -> MethodType:
	"""
	Bind a function to an instance, but without actually binding it.
	Similar to functools.partial, but with a different signature.
	"""
	if func is None:
		return partial(pseudo_bound_method, instance)
	return MethodType(func, instance)


@lru_cache(maxsize=1024)
def factors(n: int | float) -> Set[int]:
	n = abs(int(round(n)))
	return set(reduce(list.__add__, ([i, n//i] for i in range(1, int(n ** 0.5) + 1) if n % i == 0)))


@lru_cache(maxsize=2048)
def is_prime(n: int) -> bool:
	"""Check if a number is prime.

	Non-finite input is not prime rather than an error. `int(inf)` raises
	`OverflowError` from inside `range()`, which surfaced far from the cause:
	a gauge asked whether its range was prime while that range was still
	unresolved (and therefore infinite), and the traceback pointed here
	instead of at the ordering problem that produced it.
	"""
	if not isfinite(n):
		return False
	return n > 1 and all(n % i for i in range(2, int(n ** 0.5) + 1))

def is_pos(n: int | float) -> bool:
	return n > 0


def dict_in_dict(this_dict: dict, has: dict) -> bool:
	for k, v in has.items():
		if k not in this_dict:
			return False
		if isinstance(v, dict):
			if not dict_in_dict(this_dict[k], v):
				return False
		else:
			if this_dict[k] != v:
				return False
	return True
