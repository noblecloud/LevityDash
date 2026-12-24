"""Dev: read-only export of what the live display stored in QuestDB, to build realistic mock data from.

Run it on the machine that runs QuestDB (it only issues SELECTs over HTTP, stdlib only):

    python3 history_export.py OUT_DIR [--host localhost] [--port 9000] [--past-hours 72] [--ahead-days 10]

It writes, into OUT_DIR:

    summary.csv           every plugin/stream/key: row count, first and last ts, numeric min/max (all streams, incl. raw by size)
    hourly.csv            stream=hourly,  ts in [now-past, now+ahead]     (forecast and observed hours)
    daily.csv             stream=daily,   same window
    minutely.csv          stream=minutely (last 3 h .. +3 h)
    realtime.csv          the newest row of every key of stream=realtime
    log.csv               stream=log, last --past-hours, averaged to 5-minute steps (numbers only)
    log-text.csv          stream=log, newest non-numeric value of each key (condition text, names, ...)
    raw/                  the response bodies of the `raw:*` streams (the only place the app stores a forecast as it was pulled
                          for the future: the hourly/daily streams keep only rows already in the past), the newest of each
                          endpoint plus the one pulled closest to each of --raw-ages hours ago, scrubbed (see below)

Columns of the data files: ts (UTC, ISO), plugin, key, number, value. `value` is cut to 200 characters.
Nothing here may give away where the display is. Data files drop any key that mentions latitude, longitude, location,
coordinates, address, ssid and the like, and any row whose value holds a URL or a coordinate. Raw response bodies are scrubbed
recursively (those keys, station names and ids, timezone, elevation, URLs, long tokens) and each file is refused if a coordinate
found in the body (to 2 decimals) is still anywhere in it. The Aircraft plugin is skipped (--skip-plugins).
"""
import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path
from urllib import parse, request

TABLE = 'levity_samples'
SENSITIVE = re.compile(r'(lat(itude)?$|lon(g|gitude)?$|coord|location|address|ssid|password|token|apikey|api_key|secret|elevation|timezone)', re.I)
#: Extra keys dropped inside a raw response body.
BODY_SENSITIVE = re.compile(
	r'(^lat$|^lon$|^lng$|latitude|longitude|coord|location|address|ssid|password|token|apikey|api_key|secret|elevation|timezone|'
	r'utc_offset|^offset$|station|^flags$|^sys$|^name$|^id$|(^|_)(city|country|state|zip|postal|url|link|sources?)(_|$)|generationtime)', re.I)
URLISH = re.compile(r'(https?://|www\.|\b[A-Za-z0-9_-]{32,}\b)')


def exp(base: str, query: str) -> list[list[str]]:
	"""Run one SELECT through QuestDB's CSV endpoint and return the rows (header first)."""
	url = f'{base}/exp?{parse.urlencode({"query": query})}'
	with request.urlopen(url, timeout=300) as response:
		text = response.read().decode('utf-8', 'replace')
	return list(csv.reader(io.StringIO(text)))


def write(path: Path, rows: list[list[str]], keyColumn: str = 'key', skip: tuple = ()) -> int:
	header, body = rows[0], rows[1:]
	index = header.index(keyColumn) if keyColumn in header else None
	plugin = header.index('plugin') if 'plugin' in header else None
	value = header.index('value') if 'value' in header else None
	kept = [
		r for r in body
		if (index is None or not SENSITIVE.search(r[index]))
		and (plugin is None or r[plugin] not in skip)
		and (value is None or not URLISH.search(r[value]))
	]
	with open(path, 'w', newline='') as file:
		out = csv.writer(file)
		out.writerow(header)
		out.writerows(kept)
	return len(kept)


def coordinatesIn(node, found=None) -> set[str]:
	"""Every latitude/longitude-like number a body names, rounded to 2 decimals, so none can be left behind."""
	found = set() if found is None else found
	if isinstance(node, dict):
		for key, value in node.items():
			if re.search(r'^(lat|lon|lng|latitude|longitude)$', str(key), re.I) and isinstance(value, (int, float)):
				found.add(f'{abs(value):.2f}')
			else:
				coordinatesIn(value, found)
	elif isinstance(node, list):
		for item in node:
			coordinatesIn(item, found)
	return found


def scrub(node):
	"""A copy of a response body with the sensitive keys and values removed."""
	if isinstance(node, dict):
		return {k: scrub(v) for k, v in node.items() if not BODY_SENSITIVE.search(str(k))}
	if isinstance(node, list):
		return [scrub(v) for v in node]
	if isinstance(node, str) and URLISH.search(node):
		return None
	return node


def exportRaw(base: str, out: Path, ages: list[int], skip: tuple) -> int:
	"""The newest response of each raw endpoint, plus the one nearest each age (hours ago). Returns files written."""
	streams = exp(base, f"select distinct plugin, stream, key from {TABLE} where stream like 'raw:%'")[1:]
	folder = out / 'raw'
	folder.mkdir(exist_ok=True)
	written = 0
	for plugin, stream, key in streams:
		if plugin in skip:
			continue
		picks = {'latest': f"select ts, value from {TABLE} where plugin = '{plugin}' and stream = '{stream}' order by ts desc limit 1"}
		for age in ages:
			picks[f'{age}h'] = (
				f"select ts, value from {TABLE} where plugin = '{plugin}' and stream = '{stream}' "
				f"and ts <= dateadd('h', -{age}, now()) order by ts desc limit 1")
		for label, query in picks.items():
			rows = exp(base, query)[1:]
			if not rows:
				continue
			ts, text = rows[0]
			try:
				body = json.loads(text)
			except ValueError:
				continue
			coords = coordinatesIn(body)
			clean = json.dumps({'fetched': ts, 'body': scrub(body)}, separators=(',', ':'))
			if any(re.search(rf'(?<![0-9]){re.escape(c)}', clean) for c in coords):
				print(f'raw {plugin}/{key}/{label}: REFUSED, a coordinate survived the scrub', file=sys.stderr)
				continue
			name = re.sub(r'[^A-Za-z0-9_.-]', '_', f'{plugin}__{key}__{label}')
			(folder / f'{name}.json').write_text(clean)
			written += 1
	return written


def main() -> int:
	p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	p.add_argument('out')
	p.add_argument('--host', default='localhost')
	p.add_argument('--port', type=int, default=9000)
	p.add_argument('--past-hours', type=int, default=72)
	p.add_argument('--ahead-days', type=int, default=10)
	p.add_argument('--raw-ages', default='3,6,12,24,48,72,120,168', help='hours ago, comma separated: one older pull of each raw endpoint near each')
	p.add_argument('--skip-plugins', default='Aircraft', help='plugins left out entirely, comma separated')
	args = p.parse_args()
	base = f'http://{args.host}:{args.port}'
	out = Path(args.out)
	out.mkdir(parents=True, exist_ok=True)
	past, ahead = args.past_hours, args.ahead_days
	cols = "ts, plugin, key, number, substring(value, 1, 200) value"
	win = f"ts >= dateadd('h', -{past}, now()) and ts <= dateadd('d', {ahead}, now())"

	jobs = {
		'summary.csv': (
			"select plugin, stream, key, count() n, min(ts) first_ts, max(ts) last_ts, min(number) lo, max(number) hi "
			f"from {TABLE} where stream != 'raw' group by plugin, stream, key order by plugin, stream, key", 'key'),
		'hourly.csv': (f"select {cols} from {TABLE} where stream = 'hourly' and {win} order by plugin, key, ts", 'key'),
		'daily.csv': (f"select {cols} from {TABLE} where stream = 'daily' and {win} order by plugin, key, ts", 'key'),
		'minutely.csv': (
			f"select {cols} from {TABLE} where stream = 'minutely' and ts >= dateadd('h', -3, now()) and ts <= dateadd('h', 3, now()) "
			"order by plugin, key, ts", 'key'),
		'realtime.csv': (
			f"select {cols} from {TABLE} where stream = 'realtime' latest on ts partition by plugin, key", 'key'),
		'log.csv': (
			"select ts, plugin, key, avg(number) number from "
			f"{TABLE} where stream = 'log' and number is not null and ts >= dateadd('h', -{past}, now()) sample by 5m order by plugin, key, ts", 'key'),
		'log-text.csv': (
			f"select {cols} from {TABLE} where stream = 'log' and number is null latest on ts partition by plugin, key", 'key'),
	}
	skip = tuple(x for x in args.skip_plugins.split(',') if x)
	failed = 0
	for name, (query, keyColumn) in jobs.items():
		try:
			rows = exp(base, query)
			print(f'{name}: {write(out / name, rows, keyColumn, skip)} rows')
		except Exception as e:  # noqa: BLE001
			failed += 1
			print(f'{name}: FAILED {e}', file=sys.stderr)
	try:
		ages = [int(x) for x in args.raw_ages.split(',') if x]
		print(f'raw/: {exportRaw(base, out, ages, skip)} files')
	except Exception as e:  # noqa: BLE001
		failed += 1
		print(f'raw/: FAILED {e}', file=sys.stderr)
	return 1 if failed else 0


if __name__ == '__main__':
	sys.exit(main())
