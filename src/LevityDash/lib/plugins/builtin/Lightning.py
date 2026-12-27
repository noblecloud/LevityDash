"""Lightning flashes from NOAA's Geostationary Lightning Mapper (GLM) on the GOES satellites. Off by default.

GLM sees *flashes* (cloud-to-ground and cloud-to-cloud together, not told apart) as a centre point about 8 to 14 km
across, over the Americas up to about 52 degrees north. NOAA publishes the data openly: one NetCDF file for each 20
seconds in the public `noaa-goes19` (GOES-East) and `noaa-goes18` (GOES-West) buckets on AWS, read without a login. NOAA
asks for credit (`Data: NOAA GOES-R GLM`) when data is shown unaltered, and not to imply its endorsement.
Measured 12-27: a file lands about 10 to 30 s after the 20 s it covers, so a flash is on the map under a minute
after it happens. NOAA's page says "20 second product latency"; GOES-19 GLM was declared Beta maturity in January 2025.

**This is for looking at, not for safety.** Flashes can be missed or placed a few km off, files can be late or
missing, and a quiet map does not mean it is safe outside. Never use it to decide that.

Publishes `lightning.strikes` (points for `type: map`, `overlays: [{source: lightning.strikes}]`), `lightning.count`
(flashes inside the radius in the window), `lightning.nearest.distance` (km, none while nothing is in the window) and
`lightning.rate` (flashes a minute over the last five).

It needs `h5py` (`pip install h5py`); without it the plugin says so once and publishes nothing. Turn it on in
`<config dir>/plugins/Lightning.toml`:

	[plugin]
	enabled = true

	[Lightning]
	radius = 300          # km around the place, from [Location] unless latitude and longitude are set here
	window = 30           # minutes a flash is kept
	satellite = "goes19"  # goes19 (East) or goes18 (West)
	max_points = 1500
	backfill = 10         # minutes of files read when it starts
"""
import asyncio
import io
import math
import re
import time
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime, timezone
from typing import Any, Deque, Dict, List, Optional, Tuple

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.plugins.api import Key, PollingPlugin, Points

try:
	import h5py
except ImportError:  # pragma: no cover - an optional package
	h5py = None

log = LevityPluginLog.getChild('Lightning')

POINTS_KEY = 'lightning.strikes'
BUCKETS = {'goes19': 'noaa-goes19', 'goes18': 'noaa-goes18'}
PREFIX = 'GLM-L2-LCFA'
#: GLM times count from here (the NetCDF says `seconds since 2000-01-01 12:00:00`).
_J2000 = datetime(2000, 1, 1, 12, tzinfo=timezone.utc).timestamp()
_NAME = re.compile(r'_s(\d{4})(\d{3})(\d{2})(\d{2})(\d{2})(\d)_e(\d{4})(\d{3})(\d{2})(\d{2})(\d{2})(\d)_')
USER_AGENT = 'LevityDash (lightning map; https://github.com/noblecloud/LevityDash)'
FETCH_TIMEOUT = 25.0
#: Most files read in one poll: the plugin catches up after a gap without a flood of downloads.
MAX_FILES = 12

KEYS = {
	POINTS_KEY: Points('Lightning flashes', keep=1800, limit=1500),
	'lightning.count': Key('number', 'Flashes in the window'),
	'lightning.nearest.distance': Key('km', 'Nearest flash'),
	'lightning.rate': Key('number', 'Flashes a minute (last 5)'),
}


def distanceKm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
	p1, p2 = math.radians(lat1), math.radians(lat2)
	a = math.sin((p2 - p1)/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(math.radians(lon2 - lon1)/2)**2
	return 12742.0*math.asin(min(1.0, math.sqrt(a)))


def fileTimes(key: str) -> Optional[Tuple[float, float]]:
	"""`(start, end)` in epoch seconds from a file's name, or None when the name is not a GLM file's."""
	found = _NAME.search(key)
	if not found:
		return None
	times = []
	for offset in (0, 6):
		year, doy, hour, minute, second, tenth = (int(v) for v in found.groups()[offset:offset + 6])
		day = datetime(year, 1, 1, tzinfo=timezone.utc).timestamp() + (doy - 1)*86400
		times.append(day + hour*3600 + minute*60 + second + tenth/10)
	return times[0], times[1]


def parseGlm(data: bytes, lat: float, lon: float, radius: float, good: bool = True) -> List[Dict[str, Any]]:
	"""The flashes of one GLM file inside `radius` km of a place, as points (`lib/points.py`).

	Each has `lat`, `lon`, `time` (when its first event happened) and `extra` with `energy` (joules; a sensor
	count, not a strength to trust) and `area` (km2). `good` leaves out flashes with a quality flag. Pure: the caller
	runs it off the GUI thread.
	"""
	if h5py is None:
		raise RuntimeError('the Lightning plugin needs the h5py package')
	out: List[Dict[str, Any]] = []
	with h5py.File(io.BytesIO(data), 'r') as file:
		if 'flash_lat' not in file or not len(file['flash_lat']):
			return out
		lats, lons = file['flash_lat'][:].astype(float), file['flash_lon'][:].astype(float)
		cos = math.cos(math.radians(lat))
		rough = (abs(lats - lat) <= radius/111.0 + 0.5) & (abs(lons - lon)*cos <= radius/111.0 + 0.5)   # a box first: most of a file is far away
		picks = [int(i) for i in rough.nonzero()[0]]
		if not picks:
			return out
		product = float(file['product_time'][()]) + _J2000
		offsets = _scaled(file['flash_time_offset_of_first_event'], picks)
		energy = _scaled(file['flash_energy'], picks) if 'flash_energy' in file else [None]*len(picks)
		area = _scaled(file['flash_area'], picks) if 'flash_area' in file else [None]*len(picks)
		quality = file['flash_quality_flag'][:] if good and 'flash_quality_flag' in file else None
		for n, i in enumerate(picks):
			if quality is not None and int(quality[i]) not in (0, -1):
				continue
			if distanceKm(lat, lon, lats[i], lons[i]) > radius or offsets[n] is None:
				continue
			extra = {}
			if energy[n] is not None:
				extra['energy'] = energy[n]
			if area[n] is not None:
				extra['area'] = round(area[n]/1e6, 1)
			out.append({'lat': round(float(lats[i]), 4), 'lon': round(float(lons[i]), 4), 'time': round(product + offsets[n], 3), **({'extra': extra} if extra else {})})
	return out


def _scaled(variable, picks: List[int]) -> List[Optional[float]]:
	"""`variable` at `picks` with NetCDF's scale and offset applied, and None where it holds the fill value."""
	raw = variable[:]
	scale = float(variable.attrs['scale_factor'][0]) if 'scale_factor' in variable.attrs else 1.0
	offset = float(variable.attrs['add_offset'][0]) if 'add_offset' in variable.attrs else 0.0
	fill = variable.attrs['_FillValue'][0] if '_FillValue' in variable.attrs else None
	return [None if fill is not None and raw[i] == fill else float(raw[i])*scale + offset for i in picks]


def listKeys(bucket: str, prefix: str, fetch) -> List[str]:
	"""The object keys under `prefix` in a public bucket. `fetch(url) -> bytes`."""
	found: List[str] = []
	token = None
	while True:
		query = {'list-type': '2', 'prefix': prefix, 'max-keys': '1000', **({'continuation-token': token} if token else {})}
		body = fetch(f'https://{bucket}.s3.amazonaws.com/?{urllib.parse.urlencode(query)}').decode('utf-8', 'replace')
		found += re.findall(r'<Key>([^<]+)</Key>', body)
		token = re.search(r'<NextContinuationToken>([^<]+)</NextContinuationToken>', body)
		if not token:
			return found
		token = token.group(1)


def hourPrefix(when: float) -> str:
	moment = datetime.fromtimestamp(when, timezone.utc)
	return f'{PREFIX}/{moment.year}/{moment.timetuple().tm_yday:03d}/{moment.hour:02d}/'


def download(url: str) -> bytes:
	request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
	with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT) as reply:
		return reply.read()


class Lightning(PollingPlugin):
	"""Publishes ``KEYS``. See the module docstring."""

	keys = KEYS
	settings = {'interval': 30, 'radius': 300.0, 'window': 30, 'satellite': 'goes19', 'max_points': 1500, 'backfill': 10, 'latitude': '', 'longitude': ''}
	settingsSection = 'Lightning'
	interval = 30
	requiresLocation = True

	__defaultConfig__ = """
	[plugin]
	enabled = false

	[Lightning]
	radius = 300
	window = 30
	satellite = "goes19"
	max_points = 1500
	backfill = 10
	"""

	def __init__(self):
		super().__init__()
		self._seen: set = set()
		self._first = True
		self._recent: Deque[Tuple[float, float]] = deque()   # (time, distance km) inside the window
		self._warnedPackage = False

	@property
	def location(self) -> Tuple[float, float]:
		try:
			return float(self.setting('latitude')), float(self.setting('longitude'))
		except ValueError:
			return super().location

	async def onStart(self) -> None:
		window = max(1, int(self.setting('window'))) * 60
		self.declare({POINTS_KEY: Points('Lightning flashes', keep=window, limit=max(1, min(20000, int(self.setting('max_points')))))})

	async def fetch(self) -> Optional[Dict[str, Any]]:
		if h5py is None:
			if not self._warnedPackage:
				self._warnedPackage = True
				self.pluginLog.warning('Lightning: the h5py package is not installed, so there is no lightning data. Run: pip install h5py')
			return None
		bucket = BUCKETS.get(str(self.setting('satellite')).lower())
		if bucket is None:
			self.complain('satellite', f'satellite {self.setting("satellite")!r} is not one of {", ".join(BUCKETS)}')
			return None
		lat, lon = self.location
		radius = max(10.0, float(self.setting('radius')))
		now = time.time()
		window = max(1, int(self.setting('window'))) * 60
		since = now - (max(1, int(self.setting('backfill'))) * 60 if self._first else 180)
		names = await asyncio.to_thread(self._newFiles, bucket, now, since)
		points: List[Dict[str, Any]] = []
		for key in names[:MAX_FILES]:
			try:
				data = await asyncio.to_thread(download, f'https://{bucket}.s3.amazonaws.com/{urllib.parse.quote(key)}')
				points += await asyncio.to_thread(parseGlm, data, lat, lon, radius)
			except Exception as error:  # noqa: BLE001 - one bad file must not stop the rest
				self.complain('file', f'a file could not be read: {type(error).__name__}')
			self._seen.add(key)
		self._seen = {key for key in self._seen if (t := fileTimes(key)) and t[1] > now - 7200}
		self._first = False
		if points:
			limit = max(1, int(self.setting('max_points')))
			self.publishPoints(POINTS_KEY, points[-limit:])
		for point in points:
			self._recent.append((point['time'], distanceKm(lat, lon, point['lat'], point['lon'])))
		while self._recent and now - self._recent[0][0] > window:
			self._recent.popleft()
		return summary(self._recent, now)

	def _newFiles(self, bucket: str, now: float, since: float) -> List[str]:
		found: List[str] = []
		for when in sorted({since, now}):
			found += listKeys(bucket, hourPrefix(when), download)
		fresh = []
		for key in sorted(set(found)):
			times = fileTimes(key)
			if times and times[1] >= since and key not in self._seen:
				fresh.append(key)
		return fresh


def summary(recent, now: float) -> Dict[str, Any]:
	"""The scalar keys from `recent`, a sequence of `(time, distance km)` inside the window."""
	count = len(recent)
	last5 = sum(1 for t, _ in recent if now - t <= 300)
	return {
		'lightning.count': count,
		'lightning.nearest.distance': round(min((d for _, d in recent), default=math.nan), 1) if count else None,
		'lightning.rate': round(last5/5.0, 2),
	}


__plugin__ = Lightning
