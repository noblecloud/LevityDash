#!/usr/bin/env python
"""Bakes the pictures of lava and ice numbers in a process of its own at low priority, and keeps the finished ones on disk.

`Bakery.want('outdoor', 14, 'f', 'ice')` answers through the signal `ready`: at once if the number was baked before, otherwise when it is done, so
the caller keeps showing the old number until then. The numbers one degree up and down are baked after it, because one of them is usually next.

`python bakery.py --serve FOLDER` is the process: one JSON job per line in, one JSON answer per line out.
"""
import hashlib
import json
import os
import queue
import shutil
import sys
import threading
import time
from functools import lru_cache
from itertools import count
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEEP = 80                       # finished numbers, about 1 MB each
NICE = 15
SPAN = 1.0, 30.0                # °C: the span `rock.weathering` is written for (34 to 86 °F)


@lru_cache(1)
def _code() -> str:
	return hashlib.sha1(b''.join((HERE / name).read_bytes() for name in ('bake.py', 'freeze.py', 'rock.py', 'bakery.py'))).hexdigest()


def job(number: int, unit='f', look='ice', font=None, axes=None, sign='°', span=None) -> dict:
	"""What to bake for a whole number of degrees, followed by `sign`. `key` names the result, and changes with the code too. `span` is for a label
	that is stone between ice and lava: where the one ends and the other begins, in °C. The stone and the crust of the lava then go by that (`felt`)."""
	made = {'text': f'{number}{sign}', 'celsius': round((number - 32) / 1.8 if unit == 'f' else number, 3), 'look': look, 'font': font, 'axes': axes}
	if span is not None and look != 'ice':
		cold, hot = span
		made['felt'] = round(SPAN[1] + (made['celsius'] - hot) * (1 if made['celsius'] >= hot else (SPAN[1] - SPAN[0]) / (hot - cold)), 3)
	return {**made, 'key': hashlib.sha1((_code() + json.dumps(made, sort_keys=True)).encode()).hexdigest()[:20]}


def across(shape) -> list:
	"""Where the digits begin and end from left to right, in field units, from the first picture of `bake` (upper half, green: the distance to the outline)."""
	import numpy as np
	from bake import FIELD
	from PySide6.QtGui import QImage
	picture = shape.convertToFormat(QImage.Format.Format_RGB888)
	pixels = np.frombuffer(picture.constBits(), np.uint8).reshape(picture.height(), picture.bytesPerLine())[:, :picture.width() * 3]
	inside = np.nonzero((pixels[:picture.height() // 2, 1::3] < 127).any(0))[0]
	return [round(float(x) / picture.width() * FIELD[0], 4) for x in (inside.min(), inside.max() + 1)]


def make(job: dict, folder: Path) -> Path:
	"""Bakes one job into `folder`/key. The folder appears complete or not at all."""
	from bake import FONT, bake, crusted, rays
	from freeze import freeze, weather
	out, part = folder / job['key'], folder / f"{job['key']}.{os.getpid()}.part"
	font, axes = job['font'] or FONT, tuple(map(tuple, job['axes'])) if job['axes'] else None
	about = {'text': job['text'], 'look': job['look'], 'props': {}, 'hang': []}
	if job['look'] == 'ice':
		arguments, about['props'] = weather(job['celsius'])
		pictures = freeze(job['text'], axes, font, **arguments)
	elif job['look'] == 'rock':
		from rock import rockpictures, weathering
		_, ice = weather(job['celsius'])
		state = weathering(job.get('felt', job['celsius']))
		about['props'] = {**{name: ice[name] for name in ('powder', 'rim', 'bevel')}, 'wetIce': ice['wet'], **{name: round(state[name], 4) for name in ('hot', 'wet', 'flow', 'ice', 'split')}}
		pictures = rockpictures(job['text'], job['celsius'], axes=axes, path=font, felt=job.get('felt'))
	else:
		shape, light, about['hang'] = bake(job['text'], {}, axes=axes, path=font, amount=crusted(job['felt']) if 'felt' in job else 0.16)
		pictures = {'shape': shape, 'light': light, 'rays': rays(shape)}
	about['props']['celsius'] = job['celsius']
	about['ink'] = across(pictures['shape'])
	shutil.rmtree(part, ignore_errors=True)
	part.mkdir(parents=True)
	for name, picture in pictures.items():
		if not picture.save(str(part / f'{name}.png'), 'PNG', 80):       # lossless either way; packing harder takes longer than the drawing
			raise OSError(f'could not write {name}.png')
	(part / 'about.json').write_text(json.dumps(about))
	try:
		part.rename(out)
	except OSError:                                                      # another window made the same one meanwhile
		shutil.rmtree(part, ignore_errors=True)
		if not (out / 'about.json').is_file():
			raise
	return out


def tidy(folder: Path, keep=KEEP):
	"""Drops the numbers that were used longest ago."""
	used = []
	for about in folder.glob('*/about.json'):
		try:
			used.append((about.stat().st_mtime, about.parent))
		except FileNotFoundError:                                        # another window tidied it away
			pass
	for _, old in sorted(used, reverse=True)[keep:]:
		shutil.rmtree(old, ignore_errors=True)


def serve(folder: Path) -> int:
	if hasattr(os, 'nice'):
		os.nice(NICE)
	os.environ['QT_QPA_PLATFORM'] = 'offscreen'
	sys.path.insert(0, str(HERE))
	from PySide6.QtGui import QGuiApplication
	app = QGuiApplication(sys.argv[:1])  # noqa: F841, fonts need it
	folder.mkdir(parents=True, exist_ok=True)
	jobs, order = queue.PriorityQueue(), count()

	def listen():
		for line in sys.stdin:
			asked = json.loads(line)
			turn = next(order)
			jobs.put((asked.pop('ahead', False), -turn, asked))          # numbers on show first, and of those the newest
		jobs.put((-1, 0, None))                                          # the window is gone

	threading.Thread(target=listen, daemon=True).start()
	while (asked := jobs.get()[2]) is not None:
		answer, start = {'key': asked['key']}, time.perf_counter()
		try:
			if not (folder / asked['key'] / 'about.json').is_file():
				make(asked, folder)
				tidy(folder)
			answer['ms'] = round((time.perf_counter() - start) * 1000)
		except Exception as error:
			answer['error'] = f'{type(error).__name__}: {error}'
		print(json.dumps(answer), flush=True)
	return 0


if __name__ == '__main__':
	if len(sys.argv) != 3 or sys.argv[1] != '--serve':
		raise SystemExit(__doc__)
	sys.stdout.flush()
	code = serve(Path(sys.argv[2]))
	sys.stdout.flush()
	os._exit(code)              # the listening thread may still sit in a read


from PySide6.QtCore import QObject, QProcess, QTimer, Signal


class Bakery(QObject):
	"""Lives on the GUI thread and never waits."""
	#: slot, then {'folder': path of the pictures, 'text', 'look', 'props' for Ice.qml, 'hang' for Lava.qml, 'ink' left and right end of the digits}
	ready = Signal(str, object)
	#: slot, reason. The old number is still right to show.
	failed = Signal(str, str)
	RESTARTS = 3

	def __init__(self, folder: Path, parent=None, python=sys.executable):
		super().__init__(parent)
		self.folder, self.python = Path(folder), python
		self.wanted, self.asked, self.next = {}, {}, {}                  # slot -> key, key -> job sent and not answered, slot -> neighbours to bake after it
		self.process, self.deaths, self.rest = None, 0, b''

	def want(self, slot: str, degrees: float, unit='f', look='ice', font=None, axes=None, neighbours=True, sign='°', span=None):
		number = round(degrees)
		asked = job(number, unit, look, font, axes, sign, span)
		if self.wanted.get(slot) == asked['key']:
			return
		self.wanted[slot] = asked['key']
		self.next[slot] = [job(number + step, unit, look, font, axes, sign, span) for step in (1, -1)] if neighbours else []
		if not self._deliver(asked['key']):
			self._send(asked)

	def forget(self, slot: str):
		"""Nobody waits for this slot's number any more."""
		self.wanted.pop(slot, None)
		self.next.pop(slot, None)

	def stop(self):
		process, self.process = self.process, None
		if process is not None:
			process.finished.disconnect()
			process.closeWriteChannel()
			if not process.waitForFinished(300):
				process.kill()
				process.waitForFinished(1000)
		self.asked.clear()

	def _deliver(self, key: str) -> bool:
		"""Tells every slot that waits for `key`, if it is on disk."""
		folder = self.folder / key
		try:
			about = json.loads((folder / 'about.json').read_text())
			os.utime(folder / 'about.json')                              # used now, so tidied last
		except (OSError, ValueError):
			return False
		for slot in [slot for slot, wanted in self.wanted.items() if wanted == key]:
			QTimer.singleShot(0, self, lambda slot=slot: self.wanted.get(slot) == key and self.ready.emit(slot, {**about, 'folder': str(folder)}))
			for ahead in self.next.pop(slot, []):
				if not (self.folder / ahead['key'] / 'about.json').is_file():
					self._send(ahead, True)
		return True

	def _send(self, asked: dict, ahead=False):
		if asked['key'] in self.asked and (ahead or not self.asked[asked['key']].get('ahead')):
			return
		self.asked[asked['key']] = asked = {**asked, 'ahead': ahead}
		if self.process is None:
			self._start()                                                # sends everything in `asked`
		else:
			self._write(asked)

	def _write(self, asked: dict):
		self.process.write((json.dumps(asked) + '\n').encode())

	def _start(self):
		self.rest = b''
		self.process = QProcess(self)
		self.process.setProcessChannelMode(QProcess.ProcessChannelMode.ForwardedErrorChannel)
		self.process.readyReadStandardOutput.connect(self._read)
		self.process.finished.connect(self._died)
		self.process.errorOccurred.connect(lambda error: error == QProcess.ProcessError.FailedToStart and self._died())
		self.process.start(self.python, [str(Path(__file__).resolve()), '--serve', str(self.folder)])
		for asked in self.asked.values():
			self._write(asked)

	def _read(self):
		*lines, self.rest = (self.rest + self.process.readAllStandardOutput().data()).split(b'\n')
		for line in lines:
			try:
				answer = json.loads(line)
				key = answer['key']
			except (ValueError, KeyError, TypeError):                    # something else printed
				continue
			self.asked.pop(key, None)
			self.deaths = 0
			if 'error' in answer or not self._deliver(key):
				self._fail(key, answer.get('error', 'the pictures are gone'))

	def _fail(self, key: str, reason: str):
		for slot in [slot for slot, wanted in self.wanted.items() if wanted == key]:
			del self.wanted[slot]                                        # so asking again tries again
			self.failed.emit(slot, reason)

	def _died(self, *_):
		if self.process is None:
			return
		self.process.deleteLater()
		self.process = None
		self.deaths += 1
		if self.deaths <= self.RESTARTS and self.asked:
			QTimer.singleShot(1000 * self.deaths, self, lambda: self.process is None and self.asked and self._start())
			return
		lost, self.asked = list(self.asked), {}
		for key in lost:
			self._fail(key, 'the baking process keeps stopping')
