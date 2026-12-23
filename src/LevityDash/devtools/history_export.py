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

Columns of the data files: ts (UTC, ISO), plugin, key, number, value. `value` is cut to 200 characters.
Raw response bodies (stream=raw) are never exported, and any key whose name mentions latitude, longitude,
location, coordinates, address, ssid or similar is dropped, so nothing here gives away where the display is.
"""
import argparse
import csv
import io
import re
import sys
from pathlib import Path
from urllib import parse, request

TABLE = 'levity_samples'
SENSITIVE = re.compile(r'(lat(itude)?$|lon(g|gitude)?$|coord|location|address|ssid|password|token|apikey|api_key|secret|elevation_m|timezone)', re.I)


def exp(base: str, query: str) -> list[list[str]]:
	"""Run one SELECT through QuestDB's CSV endpoint and return the rows (header first)."""
	url = f'{base}/exp?{parse.urlencode({"query": query})}'
	with request.urlopen(url, timeout=300) as response:
		text = response.read().decode('utf-8', 'replace')
	return list(csv.reader(io.StringIO(text)))


def write(path: Path, rows: list[list[str]], keyColumn: str = 'key') -> int:
	header, body = rows[0], rows[1:]
	index = header.index(keyColumn) if keyColumn in header else None
	kept = [r for r in body if index is None or not SENSITIVE.search(r[index])]
	with open(path, 'w', newline='') as file:
		out = csv.writer(file)
		out.writerow(header)
		out.writerows(kept)
	return len(kept)


def main() -> int:
	p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	p.add_argument('out')
	p.add_argument('--host', default='localhost')
	p.add_argument('--port', type=int, default=9000)
	p.add_argument('--past-hours', type=int, default=72)
	p.add_argument('--ahead-days', type=int, default=10)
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
	failed = 0
	for name, (query, keyColumn) in jobs.items():
		try:
			rows = exp(base, query)
			print(f'{name}: {write(out / name, rows, keyColumn)} rows')
		except Exception as e:  # noqa: BLE001
			failed += 1
			print(f'{name}: FAILED {e}', file=sys.stderr)
	return 1 if failed else 0


if __name__ == '__main__':
	sys.exit(main())
