"""The quiet map under a radar: coast, land, borders and roads, fetched once and cached outside the repo.

Everything here is plain Python — no Qt, no theme, no plugin — so it can run on a worker while the radar keeps
painting. A radar's picture is a local flat one (north up, a straight distance scale), and over a few tens of miles
an equirectangular step is indistinguishable from a great circle, so that is the projection: `offsetMiles` for the
maths and `plotPoint` for the item pixels `radar.drawRadar` paints in.

**Sources.** [Natural Earth](https://www.naturalearthdata.com/) 1:10m land, coastline and admin boundaries (public
domain, no key) for the outline; OpenStreetMap's Overpass API for roads (ODbL, no key). Only the vector geometry is
kept and drawn again in the dashboard's own colours: no raster tiles, no labels.

**Politeness and privacy.** Every request carries `USER_AGENT`, the vector data is written under the user cache
directory (`cacheDirectory`, override `LEVITY_BASEMAP_CACHE`) and refreshed at most weekly, and a radar centre/range is
fetched once and reused. Nothing here logs or returns the centre, and no geometry for a real place belongs in the
repository: tests build synthetic lines. A missing cache plus no network is simply an empty basemap; `load` turns
any fetch or parse failure into that, so the radar still draws.
"""
from __future__ import annotations

import json
import math
import os
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional, Sequence

__all__ = [
	'BASEMAP_MODES', 'OUTLINE_TTL', 'ROADS_TTL', 'ROAD_CLASSES', 'Basemap', 'Line', 'bbox', 'bearingDistance',
	'cacheDirectory', 'clearMemoryCache', 'load', 'localMiles', 'offsetMiles', 'plotPoint', 'roadClasses',
	'roadsCacheKey',
]

#: `off` draws nothing; `outline` is coast, land and borders; `roads` adds the major roads.
BASEMAP_MODES = ('off', 'outline', 'roads')

#: The public Natural Earth GeoJSON, adapted from the 1:10m cultural and physical vectors.
_NATURAL_EARTH = 'https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/'
_SOURCES = {
	'land': 'ne_10m_land.geojson',
	'coast': 'ne_10m_coastline.geojson',
	'border': 'ne_10m_admin_0_boundary_lines_land.geojson',
	'state': 'ne_10m_admin_1_states_provinces_lines.geojson',
}

USER_AGENT = 'LevityDash-basemap/1.0 (+https://github.com/noblecloud/LevityDash; aircraft radar)'
TIMEOUT = 20.0
#: Natural Earth changes slowly and is fetched whole: a week keeps it polite.
OUTLINE_TTL = 7*86400.0
#: Roads for one centre/range, kept for the same week; a home display's centre does not move.
ROADS_TTL = 7*86400.0

#: Heaviest first. The radar keeps fewer of them as the range opens up (`roadClasses`).
ROAD_CLASSES = ('motorway', 'trunk', 'primary', 'secondary')
_ROAD_INITIAL = {'motorway': 'm', 'trunk': 't', 'primary': 'p', 'secondary': 's'}
_OVERPASS = (
	'https://overpass-api.de/api/interpreter',
	'https://overpass.kumi.systems/api/interpreter',
	'https://overpass.private.coffee/api/interpreter',
)

#: One degree of latitude, in nautical miles (a nautical mile is one minute of arc).
_MILES_PER_DEGREE = 60.0


@dataclass(frozen=True)
class Line:
	"""One piece of map geometry: `(lon, lat)` points in degrees, a kind and, for roads, a class rank."""

	kind: str  #: 'land' | 'coast' | 'border' | 'state' | 'road'
	points: tuple[tuple[float, float], ...]
	closed: bool = False
	rank: int = 0  #: a road's place in `ROAD_CLASSES`, 0 is a motorway

	@property
	def bounds(self) -> tuple[float, float, float, float]:
		"""`(south, west, north, east)`."""
		lons = [p[0] for p in self.points]
		lats = [p[1] for p in self.points]
		return min(lats), min(lons), max(lats), max(lons)


@dataclass(frozen=True)
class Basemap:
	"""What can be drawn under a radar. `lines` empty is the normal offline picture, not an error."""

	lines: tuple[Line, ...] = ()
	attribution: str = ''

	@property
	def isEmpty(self) -> bool:
		return not self.lines


# -- geometry ------------------------------------------------------------------------------------------------------


def localMiles(lat: float, lon: float, centerLat: float, centerLon: float) -> tuple[float, float]:
	"""`(east, north)` in nautical miles from the centre. Flat enough for a radar's range."""
	mean = math.radians((float(lat) + float(centerLat))/2.0)
	across = ((float(lon) - float(centerLon) + 180.0) % 360.0) - 180.0  # the short way across the date line
	east = across*math.cos(mean)*_MILES_PER_DEGREE
	north = (float(lat) - float(centerLat))*_MILES_PER_DEGREE
	return east, north


def bearingDistance(east: float, north: float) -> tuple[float, float]:
	"""`(degrees clockwise from north, nautical miles)` of an east/north offset."""
	return math.degrees(math.atan2(east, north)) % 360.0, math.hypot(east, north)


def offsetMiles(lat: float, lon: float, center: tuple[float, float]) -> tuple[float, float]:
	"""`(bearing, distance)` in degrees and nautical miles from `center`."""
	return bearingDistance(*localMiles(lat, lon, center[0], center[1]))


def plotPoint(
	lat: float, lon: float, center: tuple[float, float], top: float, radius: float, cx: float, cy: float,
) -> tuple[float, float]:
	"""Where a place lands in the radar's plot: the same linear distance scale and north-up bearings it draws blips in."""
	if top <= 0:
		return cx, cy
	bearing, distance = offsetMiles(lat, lon, center)
	reach = radius*min(distance/top, 1.0)
	angle = math.radians(bearing)
	return cx + reach*math.sin(angle), cy - reach*math.cos(angle)


def bbox(center: tuple[float, float], top: float, padding: float = 1.06) -> tuple[float, float, float, float]:
	"""`(south, west, north, east)` of a circle of `top` nautical miles, with a little margin."""
	radius = max(0.0, float(top))*padding
	dlat = radius/_MILES_PER_DEGREE
	cos = max(0.05, math.cos(math.radians(center[0])))
	dlon = dlat/cos
	return center[0] - dlat, center[1] - dlon, center[0] + dlat, center[1] + dlon


def roadClasses(top: float) -> tuple[str, ...]:
	"""The road classes worth drawing at this range: the heavier ones survive a wider view, and none beyond it.

	At a city's scale a ring road is useful; at fifty miles only the motorways still read as lines rather than as
	noise, and past a couple of hundred miles there are no roads that mean anything on a radar this size.
	"""
	if top <= 0:
		return ()
	if top <= 12:
		return ('motorway', 'trunk', 'primary', 'secondary')
	if top <= 30:
		return ('motorway', 'trunk', 'primary')
	if top <= 70:
		return ('motorway', 'trunk')
	if top <= 150:
		return ('motorway',)
	return ()


# -- where the cache lives -----------------------------------------------------------------------------------------


def cacheDirectory() -> Path:
	"""The vector cache: `LEVITY_BASEMAP_CACHE`, else `<user cache dir>/basemap` (never the repository)."""
	if override := os.environ.get('LEVITY_BASEMAP_CACHE'):
		return Path(override)
	try:
		from LevityDash import LevityDashboard
		return Path(LevityDashboard.paths.user_cache_dir)/'basemap'
	except Exception:  # noqa: BLE001 - a test import, or a cache dir before the app is up
		return Path.home()/'.cache'/'LevityDash'/'basemap'


# -- fetching and caching -------------------------------------------------------------------------------------------


def _fresh(path: Path, ttl: float, now: float) -> bool:
	try:
		return now - path.stat().st_mtime < ttl
	except OSError:
		return False


def _write(path: Path, body: bytes) -> None:
	try:
		path.parent.mkdir(parents=True, exist_ok=True)
		tmp = path.with_suffix(path.suffix + '.tmp')
		tmp.write_bytes(body)
		tmp.replace(path)
	except OSError:
		pass


def _defaultFetch(url: str, data: Optional[bytes] = None) -> bytes:
	request = urllib.request.Request(url, data=data, headers={'User-Agent': USER_AGENT})
	with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310 - constants and encoded queries
		return response.read()


def _call(fetcher: Optional[Callable], url: str, data: Optional[bytes] = None) -> bytes:
	return (fetcher or _defaultFetch)(url, data)


def _cached(url: str, path: Path, ttl: float, fetcher: Optional[Callable], now: float, data: Optional[bytes] = None) -> bytes:
	"""The bytes at `url`: from `path` when younger than `ttl`, else fetched and written there.

	A failed fetch falls back to a stale cache when there is one; with neither, the error goes to the caller. The
	caller turns that into an empty layer, never an exception on screen.
	"""
	if _fresh(path, ttl, now):
		try:
			return path.read_bytes()
		except OSError:
			pass
	try:
		body = _call(fetcher, url, data)
	except Exception:
		try:
			return path.read_bytes()
		except OSError:
			raise
	if not body:
		raise OSError(f'{url} answered with nothing')
	_write(path, body)
	return body


# -- Natural Earth -------------------------------------------------------------------------------------------------


def _rings(geometry: dict) -> list[tuple[list, bool]]:
	"""Every coordinate list in a GeoJSON geometry, and whether it is a closed polygon ring."""
	kind = geometry.get('type')
	coords = geometry.get('coordinates') or []
	match kind:
		case 'LineString':
			return [(coords, False)]
		case 'MultiLineString':
			return [(line, False) for line in coords]
		case 'Polygon':
			return [(ring, True) for ring in coords]
		case 'MultiPolygon':
			return [(ring, True) for polygon in coords for ring in polygon]
	return []


def _parseNaturalEarth(kind: str, body: bytes) -> list[Line]:
	"""Natural Earth GeoJSON as compact `Line`s. Coordinates arrive `[lon, lat]`, and stay in that order."""
	document = json.loads(body)
	features = document.get('features') if isinstance(document, dict) else document
	lines = []
	for feature in features or []:
		geometry = feature.get('geometry') or {}
		for points, closed in _rings(geometry):
			if len(points) < 2:
				continue
			try:
				if closed and points[0] == points[-1]:
					points = points[:-1]
				lines.append(Line(kind, tuple((float(p[0]), float(p[1])) for p in points), closed))
			except (TypeError, ValueError, IndexError):
				continue
	return lines


def _compact(lines: Sequence[Line]) -> bytes:
	return json.dumps(
		{'lines': [{'k': line.kind, 'c': int(line.closed), 'r': line.rank, 'p': [[round(lon, 6), round(lat, 6)] for lon, lat in line.points]} for line in lines]},
		separators=(',', ':'),
	).encode()


def _fromCompact(body: bytes) -> list[Line]:
	document = json.loads(body)
	return [
		Line(item['k'], tuple((float(p[0]), float(p[1])) for p in item['p']), bool(item.get('c')), int(item.get('r', 0)))
		for item in document['lines']
	]


def _compactOrNone(body: bytes) -> Optional[list[Line]]:
	"""The lines of our own cache file, or None when these bytes are still the source GeoJSON."""
	try:
		document = json.loads(body)
	except (TypeError, ValueError):
		return None
	if not isinstance(document, dict) or 'lines' not in document:
		return None
	try:
		return _fromCompact(body)
	except (KeyError, TypeError, ValueError):
		return None


#: Parsed Natural Earth per (cache directory, kind): 10m vectors are large, and a repaint must not parse them again.
_MEMORY: dict[tuple[str, str], tuple[Line, ...]] = {}


def clearMemoryCache() -> None:
	"""Drop the parsed vectors (tests use a fresh cache directory; nothing in the app needs this)."""
	_MEMORY.clear()


def _naturalEarth(kind: str, directory: Path, fetcher: Optional[Callable], now: float) -> tuple[Line, ...]:
	key = (str(directory), kind)
	if key in _MEMORY:
		return _MEMORY[key]
	path = directory/'natural-earth'/f'{kind}.json'
	try:
		body = _cached(_NATURAL_EARTH + _SOURCES[kind], path, OUTLINE_TTL, fetcher, now)
		lines = _compactOrNone(body)
		if lines is None:
			lines = _parseNaturalEarth(kind, body)
	except Exception:  # noqa: BLE001 - no network and no cache: no outline
		return ()
	if lines:
		_MEMORY[key] = tuple(lines)
		# Keep the compact form: the next process reads it instead of parsing 10m GeoJSON again.
		_write(path, _compact(lines))
	return tuple(lines)


# -- roads ---------------------------------------------------------------------------------------------------------


def _rangeBucket(top: float) -> float:
	"""A round fetch radius at or above `top`, so a small change of range does not ask Overpass again."""
	for size in (5.0, 10.0, 20.0, 50.0, 100.0, 200.0):
		if top <= size:
			return size
	return 200.0


def roadsCacheKey(center: tuple[float, float], top: float, classes: Sequence[str] = ()) -> str:
	"""A filename for one centre, range bucket and class set. It lives in the user cache, never the repo."""
	classes = classes or roadClasses(top)
	initials = ''.join(_ROAD_INITIAL[c] for c in classes if c in _ROAD_INITIAL) or 'none'
	return f'{center[0]:+.2f}_{center[1]:+.2f}_{_rangeBucket(top):g}_{initials}.json'


def _overpassQuery(bounds: tuple[float, float, float, float], classes: Sequence[str]) -> bytes:
	south, west, north, east = bounds
	expression = '|'.join(classes)
	query = (
		f'[out:json][timeout:25];'
		f'way["highway"~"^({expression})$"]({south:.6f},{west:.6f},{north:.6f},{east:.6f});'
		f'out tags geom;'
	)
	return urllib.parse.urlencode({'data': query}).encode()


def _parseRoads(body: bytes, classes: Sequence[str]) -> list[Line]:
	"""Overpass's `out geom` ways as road lines, only the classes asked for."""
	document = json.loads(body)
	if 'elements' not in document:
		raise ValueError(document.get('remark') or 'Overpass answered without elements')
	lines = []
	for element in document.get('elements') or []:
		highway = (element.get('tags') or {}).get('highway')
		if highway not in classes:
			continue
		geometry = element.get('geometry') or []
		if len(geometry) < 2:
			continue
		try:
			points = tuple((float(p['lon']), float(p['lat'])) for p in geometry)
		except (KeyError, TypeError, ValueError):
			continue
		lines.append(Line('road', points, False, ROAD_CLASSES.index(highway)))
	return lines


def _roads(
	center: tuple[float, float], top: float, directory: Path, fetcher: Optional[Callable], now: float,
) -> list[Line]:
	classes = roadClasses(top)
	if not classes:
		return []
	bucket = _rangeBucket(top)
	key = roadsCacheKey(center, top, classes)
	path = directory/'roads'/key
	if _fresh(path, ROADS_TTL, now):
		try:
			return _fromCompact(path.read_bytes())
		except Exception:  # noqa: BLE001 - a corrupt cache is a miss
			pass
	query = _overpassQuery(bbox(center, bucket), classes)
	for url in _OVERPASS:
		try:
			lines = _parseRoads(_call(fetcher, url, query), classes)
		except Exception:  # noqa: BLE001 - try the next mirror, then the stale cache
			continue
		_write(path, _compact(lines))
		return lines
	# Offline, or every mirror is busy: a week-old copy is still a good map.
	try:
		return _fromCompact(path.read_bytes())
	except Exception:  # noqa: BLE001
		return []


# -- the layer -----------------------------------------------------------------------------------------------------


def _nearby(lines: Iterable[Line], bounds: tuple[float, float, float, float]) -> list[Line]:
	"""The lines whose own box overlaps `bounds` (padded a little).

	A continent's land ring can have every vertex far outside a small radar view while the ring itself covers it,
	so this compares boxes rather than points. The painter clips what falls off the disc.
	"""
	south, west, north, east = bounds
	padLat, padLon = (north - south)*0.08 + 1e-6, (east - west)*0.08 + 1e-6
	south, west, north, east = south - padLat, west - padLon, north + padLat, east + padLon
	found = []
	for line in lines:
		lineSouth, lineWest, lineNorth, lineEast = line.bounds
		if lineSouth <= north and lineNorth >= south and lineWest <= east and lineEast >= west:
			found.append(line)
	return found


def load(
	center: Optional[tuple[float, float]], top: float, mode: str = 'outline', *,
	directory: Optional[Path] = None, fetcher: Optional[Callable] = None, now: Optional[float] = None,
) -> Basemap:
	"""The vector geometry for a radar centred on `center` out to `top` nautical miles.

	A mode that is not one of `BASEMAP_MODES` is the only error reported. No centre, `off`, a stale cache and a
	dead network all give an empty `Basemap`, and the radar draws without one. `fetcher(url, body)` and `now` are
	for tests; the defaults use urllib and the wall clock.
	"""
	if mode not in BASEMAP_MODES:
		raise ValueError(f'basemap is one of {", ".join(BASEMAP_MODES)}, not {mode!r}')
	if mode == 'off' or center is None or top <= 0:
		return Basemap()
	now = time.time() if now is None else now
	directory = directory or cacheDirectory()
	bounds = bbox(center, top)
	lines: list[Line] = []
	attribution: list[str] = []

	# Land first: its fill sits under the coast stroke and the roads. State lines are clutter past a short range.
	outlineKinds = ['land', 'coast', 'border'] + (['state'] if top <= 120 else [])
	for kind in outlineKinds:
		world = _naturalEarth(kind, directory, fetcher, now)
		if world:
			lines.extend(_nearby(world, bounds))

	if mode == 'roads':
		roads = _roads(center, top, directory, fetcher, now)
		visible = _nearby(roads, bounds)
		if visible:
			lines.extend(visible)
			attribution.append('© OpenStreetMap contributors')

	return Basemap(tuple(lines), ' · '.join(attribution))
