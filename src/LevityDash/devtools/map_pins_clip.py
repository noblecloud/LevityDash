#!/usr/bin/env python
"""Dev-only: render the pin map (`docs/design-references/maps/map-pins.levity`) as a still and a short clip on made-up data.

    poetry run python src/LevityDash/devtools/map_pins_clip.py OUT_DIR [--seconds 60] [--fps 8] [--speed 20] [--size 1280x720]

The overlays run on a clock this script steps (`--speed` seconds of map time per second of clip), so a strike's whole
life, a ship's track and an old report's slow fade can be watched in a few seconds. Writes `still.png`, `frames/` and
`clip.mp4` when ffmpeg is there. Base map tiles are fetched from the network.
"""
import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _seed import seedEnvironment

seedEnvironment()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from LevityDash.devtools._boot import boot, pump, render_rect, shutdown

BOARD = Path(__file__).resolve().parents[3]/'docs'/'design-references'/'maps'/'map-pins.levity'


def publishLiveAircraft(lat: float, lon: float, radius: float) -> int:
	"""Real aircraft from the public feed, run through the Aircraft plugin's own parsing, into the points store."""
	import json
	import urllib.request
	from LevityDash.lib.plugins.builtin import Aircraft
	from LevityDash.lib.points import Points, cleanPoint, store
	request = urllib.request.Request(Aircraft.feedUrl('adsb.fi', lat, lon, radius), headers={'User-Agent': 'LevityDash-dev'})
	with urllib.request.urlopen(request, timeout=20) as reply:
		data = json.load(reply)
	rows = Aircraft.parseAircraft(data, lat, lon, radius)
	now = time.time()
	store.declare('Aircraft', Aircraft.POINTS_KEY, Points('Aircraft', keep=300, limit=1000))
	store.publish('Aircraft', Aircraft.POINTS_KEY, [cleanPoint(p, now) for p in Aircraft.mapPoints(rows)])
	return len(rows)


def publishLiveLightning(lat: float, lon: float, radius: float, minutes: float) -> int:
	"""Real GLM flashes of the last `minutes`, read with the Lightning plugin's own functions, into the points store."""
	from LevityDash.lib.plugins.builtin import Lightning
	from LevityDash.lib.points import cleanPoint, store
	now = time.time()
	bucket = Lightning.BUCKETS['goes19']
	keys = []
	for when in (now - minutes*60, now):
		keys += Lightning.listKeys(bucket, Lightning.hourPrefix(when), Lightning.download)
	points = []
	for key in sorted(set(keys)):
		if (times := Lightning.fileTimes(key)) and times[1] >= now - minutes*60:
			points += Lightning.parseGlm(Lightning.download(f'https://{bucket}.s3.amazonaws.com/{key}'), lat, lon, radius)
	store.declare('Lightning', Lightning.POINTS_KEY, Lightning.Points('Lightning flashes', keep=1800, limit=1500))
	store.publish('Lightning', Lightning.POINTS_KEY, [cleanPoint(p, now) for p in points])
	return len(points)


def playLightning(app, dashboard, part, args, out, frames) -> None:
	"""Real flashes of the last N minutes, played back in order on a stepped clock: the storm as it moved."""
	from LevityDash.lib.plugins.builtin import Lightning
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.overlays import Point
	lat, lon, km, minutes = (float(v) for v in args.lightning_clip.split(','))
	now = time.time()
	bucket = Lightning.BUCKETS['goes19']
	keys = []
	for when in (now - minutes*60, now):
		keys += Lightning.listKeys(bucket, Lightning.hourPrefix(when), Lightning.download)
	flashes = []
	for key in sorted(set(keys)):
		if (times := Lightning.fileTimes(key)) and times[1] >= now - minutes*60:
			flashes += Lightning.parseGlm(Lightning.download(f'https://{bucket}.s3.amazonaws.com/{key}'), lat, lon, km)
	flashes.sort(key=lambda p: p['time'])
	print(f'{len(flashes)} flashes')
	part.setLayers(part.layers)
	for layer in part.layers:
		layer.points.clear()
	part._sources = [None]*len(part.layers)   # the story is told by this script, not by the store
	pump(app, 3.0)
	count = int(args.seconds*args.fps)
	start = now - minutes*60
	step = minutes*60/count
	index = 0
	for i in range(count + 1):
		clock = start + i*step
		part.clock = lambda c=clock: c
		fresh = []
		while index < len(flashes) and flashes[index]['time'] <= clock:
			f = flashes[index]
			fresh.append(Point(lat=f['lat'], lon=f['lon'], time=f['time']))
			index += 1
		for layer in part.layers:
			layer.add(fresh, clock)
			layer.expire(clock)
		part.tick()
		pump(app, 0.05)
		render_rect(dashboard.scene, dashboard.scene.sceneRect(), str(frames/f'f{i:04d}.png'), scale=1.0)
		if i == count:
			render_rect(dashboard.scene, dashboard.scene.sceneRect(), str(out/'still.png'), scale=2.0)
	if shutil.which('ffmpeg'):
		subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-framerate', str(args.fps), '-i', str(frames/'f%04d.png'),
			'-pix_fmt', 'yuv420p', '-crf', '20', str(out/'clip.mp4')], check=False)


def main() -> int:
	parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument('out')
	parser.add_argument('--seconds', type=float, default=12.0, help='length of the clip')
	parser.add_argument('--fps', type=int, default=8)
	parser.add_argument('--speed', type=float, default=25.0, help='seconds of map time per second of clip')
	parser.add_argument('--size', default='1280x720')
	parser.add_argument('--board', default=str(BOARD))
	parser.add_argument('--scenario', default='hot-clear-day', help='read by _seed before the import; a throwaway config either way')
	parser.add_argument('--seed', help='unused: the render uses the seed of --scenario')
	parser.add_argument('--live-lightning', metavar='LAT,LON,KM,MINUTES', help='publish real GOES GLM flashes of the last MINUTES under lightning.strikes and render a still; use with maps/map-lightning.levity')
	parser.add_argument('--demo-rings', metavar='LAT,LON', help='publish four made-up distance-only strikes (rings) round this place under demo.rings and render a still; use with maps/map-rings.levity')
	parser.add_argument('--theme', help='force a theme (a light one, to see the pins on a light map)')
	parser.add_argument('--lightning-clip', metavar='LAT,LON,KM,MINUTES', help='real GLM flashes of the last MINUTES played back over --seconds of clip, a storm marching across the map')
	parser.add_argument('--live-aircraft', metavar='LAT,LON,NMI', help='publish real aircraft (adsb.fi) around this place under aircraft.points and render a still on the real clock; use with docs/design-references/maps/map-aircraft.levity')
	args = parser.parse_args()
	out = Path(args.out)
	frames = out/'frames'
	shutil.rmtree(frames, ignore_errors=True)
	frames.mkdir(parents=True, exist_ok=True)
	width, height = (int(v) for v in args.size.lower().split('x'))
	app, dashboard = boot(levity=args.board, size=(width, height), settle=6.0, plugins=False)
	try:
		from LevityDash.devtools._boot import named_items
		if args.theme:
			from LevityDash.lib.ui.colors import theme as themes
			themes.set_override(args.theme)
			pump(app, 3.0)
		item = named_items(dashboard.scene)['map']
		if args.theme:
			item._reload()
			pump(app, 8.0)
		part = item._overlayPart
		if args.demo_rings:
			from LevityDash.lib.points import Points, cleanPoint, store
			lat, lon = (float(v) for v in args.demo_rings.split(','))
			now = time.time()
			store.declare('Demo', 'demo.rings', Points('Rings', keep=1800, limit=50))
			store.publish('Demo', 'demo.rings', [cleanPoint({'lat': lat, 'lon': lon, 'time': now - age, 'radius': km*1000, 'label': f'{km} km'}, now) for age, km in ((500, 31), (330, 22), (170, 15), (40, 9))])
			pump(app, 5.0)
			render_rect(dashboard.scene, dashboard.scene.sceneRect(), str(out/'still.png'), scale=2.0)
			return 0
		if args.live_lightning:
			lat, lon, km, minutes = (float(v) for v in args.live_lightning.split(','))
			count = publishLiveLightning(lat, lon, km, minutes)
			print(f'{count} flashes published')
			pump(app, 6.0)
			render_rect(dashboard.scene, dashboard.scene.sceneRect(), str(out/'still.png'), scale=2.0)
			return 0
		if args.lightning_clip:
			playLightning(app, dashboard, part, args, out, frames)
			return 0
		if args.live_aircraft:
			count = publishLiveAircraft(*(float(v) for v in args.live_aircraft.split(',')))
			print(f'{count} aircraft published')
			pump(app, 8.0)
			render_rect(dashboard.scene, dashboard.scene.sceneRect(), str(out/'still.png'), scale=2.0)
			return 0
		# let the tiles arrive, then take the clock over: the story begins now and runs `--speed` times faster
		pump(app, 6.0)
		start = time.time()
		clock = [start]
		part.clock = lambda: clock[0]
		for layer in part.layers:   # the stories were told in real time while the tiles loaded: start them over at our clock
			layer.points.clear()
			layer.tracks.clear()
		part.setLayers(part.layers)
		count = int(args.seconds*args.fps)
		scene = dashboard.scene
		for i in range(count + 1):
			clock[0] = start + i*args.speed/args.fps
			part.tick()
			pump(app, 0.05)
			render_rect(scene, scene.sceneRect(), str(frames/f'f{i:04d}.png'), scale=1.0)
			if i == count*2//3:
				render_rect(scene, scene.sceneRect(), str(out/'still.png'), scale=2.0)
		print(f'{count + 1} frames in {frames}')
		if shutil.which('ffmpeg'):
			subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-framerate', str(args.fps), '-i', str(frames/'f%04d.png'),
				'-pix_fmt', 'yuv420p', '-crf', '20', str(out/'clip.mp4')], check=False)
		return 0
	finally:
		shutdown(dashboard)


if __name__ == '__main__':
	raise SystemExit(main())
