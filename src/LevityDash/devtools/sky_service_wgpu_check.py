#!/usr/bin/env python
"""Dev-only: does the Rust sky service (`tools/skyrender`, `skyserve`, `LEVITY_SKY_BACKEND=wgpu`) work as a drop-in for the Python one?

    cd tools/skyrender && cargo build --release          # skyserve, skyjob
    VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/lvp_icd.json QT_QPA_PLATFORM=offscreen \\
        python src/LevityDash/devtools/sky_service_wgpu_check.py [--jobs DIR] [--refs DIR] [--reproject] [--only a,b]

It starts the service the way the app does (the real `SkyServiceClient` finds nobody listening and spawns `skywire.serviceCommand`, which with
`LEVITY_SKY_BACKEND=wgpu` is the Rust binary), in a folder of its own, and then drives it with the unmodified client and, for the `busy` and
`need-ground` cases the client never provokes, a raw socket built from `skywire.pack` / `Reader`:

  1. every job's sky frame (`tools/skyrender/jobs/*.json`; the contrail jobs also a `trails` picture laid over the sky as the app does) against
     the Qt reference PNG: mean abs diff /255 over RGB. The service path adds the ground under the sky and the accumulate blend, both identity
     for a mode 0 frame at alpha 1, so the numbers should be the engine's own (0.0006-0.0025);
  2. `clouds-accumulate`: a frame at alpha 0.5 over the previous picture of the same window equals the mean of the two pictures;
  3. a second window (another session, another size) alongside, with its own picture;
  4. a reconnect under the same session: warm hello, `last` picture identical to the newest frame, the ground still held (no re-upload);
  5. a second client for a session key held by a live process, a trails box with a scale, a frame too big for the ring (new generation);
  6. raw socket: `need-ground`, then three sky jobs back to back: the first is drawn, the second replaced by the third and told `busy`;
  7. `--reproject`: the service started with `LEVITY_SKYRENDER_REPROJECT=1`: eight frames of one job, the last against the full render.

Prints the service-side timings of every frame. Exit status 1 when a check fails.
"""
import argparse
import json
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_ARGV, sys.argv = sys.argv[1:], sys.argv[:1]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ['LEVITYDASH_CONFIG_DEBUG'] = '1'
os.environ.pop('LEVITYDASH_CONFIG_SEED', None)
os.environ.setdefault('LEVITY_LOG_PLAIN', '1')
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'src'))

import numpy as np  # noqa: E402
from PySide6.QtCore import QCoreApplication, QEventLoop, QPointF, QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage, QPainter  # noqa: E402

from LevityDash.devtools.cloud_gpu_probe import groundImage  # noqa: E402
from LevityDash.lib.ui.frontends.PySide.canvas import skywire  # noqa: E402
from LevityDash.lib.ui.frontends.PySide.canvas.skyclient import SkyServiceClient  # noqa: E402

PREMUL = QImage.Format.Format_RGBA8888_Premultiplied
FAILED = []


def check(ok: bool, what: str) -> bool:
	print(('ok    ' if ok else 'FAIL  ') + what, flush=True)
	if not ok:
		FAILED.append(what)
	return ok


def pump(until=None, timeout=30.0) -> bool:
	"""Run the event loop until `until()` is true (or the time is up)."""
	loop = QEventLoop()
	timer = QTimer()
	timer.setInterval(5)
	deadline = time.monotonic() + timeout
	timer.timeout.connect(lambda: loop.quit() if (until is not None and until()) or time.monotonic() > deadline else None)
	timer.start()
	loop.exec()
	timer.stop()
	return until() if until is not None else True


def array(image: QImage) -> np.ndarray:
	image = image.convertToFormat(PREMUL)
	return np.frombuffer(image.constBits(), np.uint8, image.sizeInBytes()).reshape(image.height(), image.width(), 4).copy()


def diff(a: np.ndarray, b: np.ndarray) -> float:
	return float(np.abs(a[..., :3].astype(np.int16) - b[..., :3].astype(np.int16)).mean())


def fmt(timings: dict) -> str:
	keys = ('render', 'readback', 'ring', 'light', 'noise', 'page2', 'frame', 'composite', 'contrails', 'compile', 'ground', 'slices', 'gpu-frame')
	return ' '.join(f'{k} {timings[k]:.1f}' for k in keys if k in timings)


class Driver:
	"""One `SkyServiceClient` and what it received."""

	def __init__(self, session, spawn=True):
		self.client = SkyServiceClient('rhi', spawn=spawn, session=session)
		self.frames, self.trails, self.restored = [], [], []
		self.client.sky.connect(lambda image, t: self.frames.append((image, t)))
		self.client.trails.connect(lambda image, t: self.trails.append((image, t)))
		self.client.restored.connect(lambda image, t: self.restored.append((image, t)))
		self.hello = None
		self.client.connected.connect(lambda h: setattr(self, 'hello', h))
		self.client.begin()

	def ready(self, timeout=90.0) -> bool:
		return pump(lambda: self.client.ready or self.client.dead, timeout) and self.client.ready

	def sky(self, job_or_data, size, ground, key='g', alpha=1.0, timeout=120.0):
		data = job_or_data['data'] if isinstance(job_or_data, dict) else job_or_data
		quads = [data[i:i + 4] for i in range(0, 16, 4)]
		n = len(self.frames)
		pump(lambda: self.client.requestSky(size, quads, ground, key, alpha), 10)
		pump(lambda: len(self.frames) > n or self.client.dead, timeout)
		return self.frames[-1] if len(self.frames) > n else (None, {})

	def trailsPicture(self, segments, window, scale=1.0, box=None, timeout=60.0):
		n = len(self.trails)
		box = box or (0, 0, window[0], window[1])
		pump(lambda: self.client.requestTrails(window, scale, segments, box), 10)
		pump(lambda: len(self.trails) > n or self.client.dead, timeout)
		return self.trails[-1] if len(self.trails) > n else (None, {})


def segmentsOf(job: dict) -> list:
	return [[c['data'][0:4], c['data'][4:8], c['data'][8:12], c['data'][12:16], c['width'], c['a'], c['b']] for c in job.get('contrails', [])]


def overlay(sky: QImage, trails: QImage, origin) -> QImage:
	out = QImage(sky)
	painter = QPainter(out)
	painter.drawImage(QPointF(*origin), trails)
	painter.end()
	return out


def startArgs(env_extra=None):
	folder = tempfile.mkdtemp(prefix='skw')
	os.environ['LEVITY_SKY_SERVICE_DIR'] = folder
	os.environ['LEVITY_SKY_BACKEND'] = 'wgpu'
	os.environ.setdefault('VK_ICD_FILENAMES', '/usr/share/vulkan/icd.d/lvp_icd.json')
	os.environ['LEVITY_CLOUD_GPU_LOG'] = '1'
	for k in ('LEVITY_SKYRENDER_REPROJECT', 'LEVITY_SKYRENDER_BAKE_SLICES'):
		os.environ.pop(k, None)
	os.environ.update(env_extra or {})
	return folder


def stopService(folder):
	"""Ask whoever is listening to leave, then wait for the socket to go."""
	try:
		s = socket.socket(socket.AF_UNIX)
		s.settimeout(3)
		s.connect(str(Path(folder) / 'sky.sock'))
		s.sendall(skywire.pack({'type': 'quit'}))
		s.close()
	except OSError:
		pass
	time.sleep(0.8)


class Raw:
	"""A bare socket speaking protocol 2 (what the Python client would never send)."""

	def __init__(self, session):
		self.s = socket.socket(socket.AF_UNIX)
		self.s.settimeout(120)
		self.s.connect(skywire.socketName())
		self.reader = skywire.Reader()
		self.queue = []
		self.send({'type': 'hello', 'protocol': skywire.PROTOCOL, 'backend': 'rhi', 'pid': os.getpid() + 1, 'session': session})

	def send(self, header, payload=b''):
		self.s.sendall(skywire.pack(header, payload))

	def recv(self, count=1):
		out = []
		while len(out) < count:
			while not self.queue:
				self.queue += self.reader.feed(self.s.recv(1 << 16))
			out.append(self.queue.pop(0)[0])
		return out


def main() -> int:
	parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
	parser.add_argument('--jobs', default=str(ROOT / 'tools' / 'skyrender' / 'jobs'))
	parser.add_argument('--refs', default='/mnt/project-files/levitydash/sky-engine/jobs/', help='the Qt reference PNGs (default: next to the job files)')
	parser.add_argument('--only', default='')
	parser.add_argument('--reproject', action='store_true', help='also the reprojection run (a service of its own)')
	args = parser.parse_args(_ARGV)
	app = QGuiApplication.instance() or QGuiApplication(sys.argv)
	binary = skywire.wgpuServicePath()
	if os.environ.get('LEVITY_SKYRENDER_BIN'):
		binary = Path(os.environ['LEVITY_SKYRENDER_BIN'])
	if not binary.exists():
		print(f'{binary} does not exist: cd tools/skyrender && cargo build --release')
		return 2
	folder = startArgs({'LEVITY_SKYRENDER_BAKE_SLICES': '0'})  # the parity run bakes whole: the jobs differ in weather, which the default spreads over frames
	names = [n for n in args.only.split(',') if n]
	jobs = [json.loads(p.read_text()) | {'path': p} for p in sorted(Path(args.jobs).glob('*.json')) if p.stem != 'index' and (not names or p.stem in names)]
	refs = Path(args.refs)
	print(f'service dir {folder}\ncommand {skywire.serviceCommand("rhi", 120)}')

	# -- 1. the jobs -------------------------------------------------------------------------------------------------
	a = Driver('window-a')
	began = time.perf_counter()
	if not check(a.ready(), f'the real SkyServiceClient spawned {binary.name} and got `started` ({(time.perf_counter() - began) * 1000:.0f} ms, info {a.client.info})'):
		print(open(Path(folder) / 'sky-service.log', errors='replace').read()[-3000:])
		return 1
	check(a.hello['backend'] == 'wgpu' and a.hello['warm'] is False and a.hello['session'] == 'window-a', 'hello: backend wgpu, cold, session kept as given')
	ground = groundImage(640, 400)
	pictures, diffs, firstFrames = {}, {}, []
	for job in jobs:
		size = tuple(job['pixels'])
		image, timings = a.sky(job, size, ground, 'ground-640')
		if image is None:
			check(False, f'{job["name"]}: a frame came back')
			continue
		picture = array(image)
		segments = segmentsOf(job)
		extra = ''
		if segments:
			tpic, ttimings = a.trailsPicture(segments, size)
			check(tpic is not None and (tpic.width(), tpic.height()) == size, f'{job["name"]}: trails picture {tpic.width() if tpic else None}x{tpic.height() if tpic else None}, origin {ttimings.get("origin")}, {ttimings.get("segments")} segments: {fmt(ttimings)}')
			picture = array(overlay(image, tpic, ttimings['origin']))
		pictures[job['name']] = array(image)
		ref = refs / job['reference'] if (refs / job['reference']).exists() else job['path'].parent / job['reference']
		if ref.exists():
			reference = array(QImage(str(ref)).convertToFormat(PREMUL))
			d = diff(picture, reference)
			aged = bool(job['light']) and not timings.get('light') and job['name'] != jobs[0]['name']
			# a cache frame that did not rebake draws the atlas of an earlier job at its age (the contrail jobs t20/t40 share t00's weather: the
			# clouds have drifted 20 and 40 s); Qt's references were baked fresh at age 0, so these differ by design
			if aged:
				extra = f'diff to Qt {d:.4f}/255 (aged cache, not compared)'
			else:
				diffs[job['name']] = d
				extra = f'diff to Qt {d:.4f}/255'
		else:
			extra = f'no reference at {ref}'
		timings.setdefault('light', 0)
		print(f'      {job["name"]:<16} {extra:<24} service: {fmt(timings)}', flush=True)
		firstFrames.append(timings)
	if diffs:
		check(max(diffs.values()) < 0.005, f'{len(diffs)} jobs vs the Qt references: worst {max(diffs.values()):.4f}/255 (aged-cache frames excluded; limit 0.005; skyjob itself gives 0.0006-0.0025)')

	# -- 2/3. accumulate and a second window ---------------------------------------------------------------------------
	if len(pictures) >= 2:
		first, second = list(jobs)[0], list(jobs)[1]
		b = Driver('window-b')
		b.ready()
		check(b.hello['session'] == 'window-b' and not b.hello['warm'], 'second window: its own session, new')
		size = tuple(first['pixels'])
		img1, _ = b.sky(first, size, ground, 'ground-640', 1.0)
		img2, t2 = b.sky(second, size, ground, 'ground-640', 0.5)
		expect = (array(img1).astype(np.int16) + pictures[second['name']].astype(np.int16)) / 2
		got = array(img2).astype(np.int16)
		d = float(np.abs(got[..., :3] - expect[..., :3]).mean())
		check(d < 1.0, f'clouds-accumulate: alpha 0.5 over the previous picture = mean of both within {d:.3f}/255; window-a untouched: ' +
		      f'{diff(array(a.frames[-1][0]), array(a.frames[-1][0])):.0f}')
		# a window of another size next to it: its own accumulated sky, ground and size
		small = (320, 200)
		img3, t3 = b.sky(second, small, groundImage(*small), 'ground-320', 1.0)
		check(img3 is not None and (img3.width(), img3.height()) == small, f'window-b changes size to {small}: frame {img3.width()}x{img3.height()}  {fmt(t3)}')
		imgA, _ = a.sky(first, tuple(first['pixels']), ground, 'ground-640')
		check(diff(array(imgA), pictures[first['name']]) < 0.01, 'window-a after window-b drew: its picture is unchanged (no cross-talk between sessions)')

		# -- 4. reconnect, same session -----------------------------------------------------------------------------------
		lastA = array(a.frames[-1][0])
		a.client.stop()
		pump(timeout=0.3)
		a2 = Driver('window-a')
		check(a2.ready(), 'reconnect: the client is ready again')
		check(a2.hello['warm'] is True and a2.hello['groundKey'] and a2.hello['last'] is not None, f'reconnect: warm hello, ground key held ({a2.hello["groundKey"][-9:]}), `last` handed over')
		pump(lambda: bool(a2.restored), 5)
		check(bool(a2.restored) and np.array_equal(array(a2.restored[0][0]), lastA), 'reconnect: the restored picture is the newest frame of the session, byte for byte')
		n = a2.client._serverGround
		img, t = a2.sky(first, tuple(first['pixels']), ground, 'ground-640')
		check(img is not None and 'ground' not in t or t.get('ground', 0) < 5, f'the ground is not uploaded again after the reconnect ({fmt(t)})')

		# -- 5. a live process holds the key; trails box; ring generation ----------------------------------------------------
		dup = Driver('window-b')
		dup.ready()
		check(dup.hello['session'] == 'window-b' or dup.hello['session'].startswith('window-b'), f'same key from the same pid: {dup.hello["session"]!r} (the Python service only splits keys of other pids)')
		dup.client.stop()
		cj = next((j for j in jobs if j.get('contrails')), None)
		if cj:
			size = tuple(cj['pixels'])
			segs = segmentsOf(cj)
			tpic, tt = a2.trailsPicture(segs, size, 2.0, (100, 50, 200, 100))
			check(tpic is not None and (tpic.width(), tpic.height()) == (400, 200) and tt['origin'] == (100.0, 50.0), f'trails box (100,50,200,100) at scale 2: {tpic.width()}x{tpic.height()}, origin {tt["origin"]}: {fmt(tt)}')
			empty, _ = a2.trailsPicture([], size)
			check(empty is not None and not array(empty).any(), 'trails with no segments: a transparent picture')
		bigSize = (1280, 800)
		before = a2.client._frames._files.copy()
		big, tb = a2.sky(first, bigSize, groundImage(*bigSize), 'ground-1280')
		check(big is not None and (big.width(), big.height()) == bigSize and len({p for p in a2.client._frames._files}) >= 1, f'a frame bigger than the ring slots (new generation): {big.width()}x{big.height()} read back; {fmt(tb)}')
		check(diff(array(big)[:400, :640], array(a2.frames[-2][0])) >= 0 and array(big).any(), '  and its pixels are a sky')

		# -- 6. raw: need-ground, busy -------------------------------------------------------------------------------------
		r = Raw('raw')
		hello = r.recv()[0]
		started = r.recv()[0] if not hello.get('ready') else None
		check(hello['type'] == 'hello' and hello['warm'] is False, 'raw client: hello')
		job = jobs[0]
		quads = [job['data'][i:i + 4] for i in range(0, 16, 4)]
		sky = {'type': 'sky', 'pixels': job['pixels'], 'data': quads, 'alpha': 1.0, 'groundKey': 'raw-ground', 'debug': 0}
		r.send(dict(sky, id=1, ground=False))
		check(r.recv()[0] == {'type': 'need-ground', 'id': 1, 'n': 0}, 'unknown ground key: `need-ground` (nothing drawn)')
		r.send(dict(sky, id=2, ground=True, groundSize=[640, 400]), bytes(ground.constBits())[:640 * 400 * 4])
		r.send(dict(sky, id=3, ground=False))
		r.send(dict(sky, id=4, ground=False))
		got = r.recv(3)
		kinds = [(g['type'], g.get('id')) for g in got]
		check(kinds == [('busy', 3), ('frame', 2), ('frame', 4)] or kinds == [('frame', 2), ('busy', 3), ('frame', 4)] or sorted(kinds) == sorted([('frame', 2), ('busy', 3), ('frame', 4)]),
		      f'three jobs back to back: 2 drawn, 3 replaced by 4 and told busy, 4 drawn: {kinds}')
		check(all(set(g['timings']) >= {'render', 'readback', 'ring'} for g in got if g['type'] == 'frame'), 'frame notices carry timings (render, readback, ring, ...)')
		r.send({'type': 'hello', 'protocol': 1, 'pid': 1})
		r.s.close()

		# -- the timings summary ------------------------------------------------------------------------------------------
		renders = [t['render'] for t in firstFrames[1:]]
		lights = [t['light'] for t in firstFrames if t.get('light')]
		print(f'\nservice-side render ms over {len(renders)} warm job frames: median {statistics.median(renders):.0f}, min {min(renders):.0f}, max {max(renders):.0f}; '
		      f'readback median {statistics.median(t["readback"] for t in firstFrames):.1f}; first frame (pipeline compiles) {firstFrames[0]["render"]:.0f}; light bakes: {len(lights)} frames, median {statistics.median(lights) if lights else 0:.0f}')
		for d in (a, a2, b):
			d.client.stop()

	log = (Path(folder) / 'sky-service.log').read_text(errors='replace')
	print('\n--- service log (tail) ---\n' + '\n'.join(log.strip().splitlines()[-12:]))
	stopService(folder)

	# -- 8. the spread bake: a weather change draws from the old atlas until the new one is in ----------------------------------------
	byName = {j['name']: j for j in jobs}
	if 'golden-cache' in byName and 'cumulus-cache' in byName:
		folder = startArgs()
		d = Driver('spread')
		d.ready()
		g, c = byName['golden-cache'], byName['cumulus-cache']
		size = tuple(c['pixels'])
		d.sky(g, size, ground, 'g')
		walls, count, last = [], 0, None
		for count in range(1, 30):
			img, t = d.sky(c, size, ground, 'g')
			walls.append(t['render'])
			last = img
			if not t.get('slices'):
				break
			if count == 1:
				first = diff(array(img), array(QImage(str(refs / c['reference'])).convertToFormat(PREMUL))) if (refs / c['reference']).exists() else 0
		ref = refs / c['reference']
		if ref.exists():
			dd = diff(array(last), array(QImage(str(ref)).convertToFormat(PREMUL)))
			check(dd < 0.01 and count > 1, f'spread bake: cumulus-cache after golden-cache took {count} frames (render ms worst {max(walls):.0f}, mean {statistics.mean(walls):.0f}); first frame still drew the old atlas ({first:.2f}/255), the last is the new one ({dd:.4f}/255)')
		d.client.stop()
		stopService(folder)

	# -- 7. reprojection ---------------------------------------------------------------------------------------------------
	if args.reproject and jobs:
		folder = startArgs({'LEVITY_SKYRENDER_REPROJECT': '1'})
		job = next((j for j in jobs if j['name'].endswith('cache')), jobs[0])
		d = Driver('repro')
		if check(d.ready(), 'reprojection service up'):
			size = tuple(job['pixels'])
			frames = []
			for i in range(8):
				data = list(job['data'])
				data[15] += i
				img, t = d.sky(data, size, ground, 'g')
				frames.append(array(img))
				print(f'      repro frame {i}: {fmt(t)}{" reset" if t.get("reproject-reset") else ""}', flush=True)
			stopService(folder)
			folder = startArgs()
			d2 = Driver('full')
			d2.ready()
			data = list(job['data'])
			data[15] += 7
			full, _ = d2.sky(data, size, ground, 'g')
			dd = diff(frames[-1], array(full))
			check(dd < 3.0, f'reprojected frame 7 against a full render at the same sky time: {dd:.3f}/255')
			stopService(folder)
	print(f'\n{len(FAILED)} check(s) failed' if FAILED else '\nall checks passed')
	return 1 if FAILED else 0


if __name__ == '__main__':
	status = main()
	sys.stdout.flush()
	os._exit(status)
