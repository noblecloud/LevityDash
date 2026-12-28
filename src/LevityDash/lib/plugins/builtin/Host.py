"""Vitals of the machine LevityDash runs on, read with ``psutil``. Off by default.

Publishes, once every ``interval`` seconds:

- ``system.cpu.usage``, ``system.memory.usage``, ``system.disk.usage``: shares of the whole, as percentages.
- ``system.cpu.temperature``: in Celsius, where the platform reports one (Linux and most single-board
  computers do; macOS does not).
- ``system.battery.charge``: a percentage, only on a machine with a battery.
- ``system.network.down`` and ``system.network.up``: kilobytes per second, over every interface.
- ``system.process.count``: how many processes are running.
- ``system.process.top.N.name``, ``.pid``, ``.cpu`` and ``.memory`` for N = 1 to ``top``: whichever process ranks
  Nth by CPU right now. A panel binds to a slot and never to a process, so the ranking can change under it.
  This is what ``docs/design-references/presets/process-table.levity`` reads.

Percentages are worked out as fractions (0.458 is 45.8 %), and the keys say so. A process's ``cpu`` is a share of the
whole machine, not of one core.

**It is off until you turn it on.** Set this in ``<config dir>/plugins/Host.toml``, then restart:

	[plugin]
	enabled = true

	[Host]
	interval = 2
	top = 6

A key a scenario also defines is left to the scenario, so renders stay repeatable. The plugin skips itself
(and says so once in the log) when ``psutil`` cannot be imported.

``Mock`` publishes made-up values for several of the same ``system.*`` keys. Run one or the other.
"""
import os
import time
from typing import Any, Dict, Optional

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.plugins.api import Key, PollingPlugin

log = LevityPluginLog.getChild('Host')

try:
	import psutil
except ImportError:  # pragma: no cover - psutil is a dependency; this is for a stripped install
	psutil = None
	log.warning('Host: psutil is not installed, so the Host plugin is off')
	__disabled__ = True

#: The most process slots the schema declares. ``[Host] top`` picks how many are published, up to this.
TOP_MAX = 10
TEMPERATURE_SENSORS = ('coretemp', 'k10temp', 'cpu_thermal', 'cpu-thermal', 'zenpower', 'soc_thermal')

HOST_KEYS: Dict[str, Key] = {
	'system.cpu.usage': Key('%', 'CPU', fraction=True),
	'system.memory.usage': Key('%', 'Memory', fraction=True),
	'system.disk.usage': Key('%', 'Disk', fraction=True),
	'system.cpu.temperature': Key('c', 'CPU temperature'),
	'system.battery.charge': Key('%', 'Battery', fraction=True),
	'system.network.down': Key('number', 'Download (kB/s)'),
	'system.network.up': Key('number', 'Upload (kB/s)'),
	'system.process.count': Key('number', 'Processes'),
}
for _n in range(1, TOP_MAX + 1):
	HOST_KEYS.update({
		f'system.process.top.{_n}.name': Key('text', 'Name'),
		f'system.process.top.{_n}.pid': Key('number', 'PID'),
		f'system.process.top.{_n}.cpu': Key('%', 'CPU', fraction=True),
		f'system.process.top.{_n}.memory': Key('%', 'Mem', fraction=True),
	})


def _share(percent: Optional[float]) -> float:
	"""A psutil percentage (0 to 100) as a fraction, held inside 0 to 1."""
	return round(min(1.0, max(0.0, (percent or 0.0) / 100)), 4)


class Counters:
	"""What the last reading left behind: the network totals and when they were taken, to turn them into a rate."""

	def __init__(self):
		self.net: Optional[tuple] = None
		self.at: float = 0.0


def readHost(ps: Any, counters: Counters, top: int = 6, now: Optional[float] = None) -> Dict[str, Any]:
	"""One reading of the host as ``{key: value}``. A thing the platform cannot report is left out. ``ps`` is ``psutil``.

	The first reading has no network rate yet and its per-process CPU is 0, so the first ranking is by memory only
	in effect; both settle on the second reading.
	"""
	now = time.monotonic() if now is None else now
	out: Dict[str, Any] = {
		'system.cpu.usage': _share(ps.cpu_percent(interval=None)),
		'system.memory.usage': _share(ps.virtual_memory().percent),
		'system.disk.usage': _share(ps.disk_usage(os.path.abspath(os.sep)).percent),
	}
	sensors = getattr(ps, 'sensors_temperatures', None)
	if sensors is not None:
		try:
			readings = sensors() or {}
			chosen = next((readings[n] for n in TEMPERATURE_SENSORS if readings.get(n)), None)
			chosen = chosen or next((r for r in readings.values() if r), None)
			if chosen:
				out['system.cpu.temperature'] = round(float(chosen[0].current), 1)
		except Exception as e:  # noqa: BLE001 - a flaky sensor must not stop the rest
			log.debug(f'Host: no temperature: {e}')
	battery = getattr(ps, 'sensors_battery', None)
	if battery is not None:
		try:
			if (b := battery()) is not None:
				out['system.battery.charge'] = _share(b.percent)
		except Exception as e:  # noqa: BLE001
			log.debug(f'Host: no battery: {e}')
	try:
		net = ps.net_io_counters()
		if counters.net is not None and now > counters.at:
			span = now - counters.at
			out['system.network.down'] = max(0, round((net.bytes_recv - counters.net[0]) / span / 1024))
			out['system.network.up'] = max(0, round((net.bytes_sent - counters.net[1]) / span / 1024))
		counters.net, counters.at = (net.bytes_recv, net.bytes_sent), now
	except Exception as e:  # noqa: BLE001
		log.debug(f'Host: no network counters: {e}')

	cores = max(1, ps.cpu_count() or 1)
	rows = []
	count = 0
	for process in ps.process_iter(['pid', 'name', 'cpu_percent', 'memory_percent']):
		count += 1
		info = process.info
		rows.append((info.get('cpu_percent') or 0.0, info.get('memory_percent') or 0.0, info.get('pid'), info.get('name') or '?'))
	out['system.process.count'] = count
	rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
	for rank, (cpu, memory, pid, name) in enumerate(rows[:max(0, min(top, TOP_MAX))], start=1):
		prefix = f'system.process.top.{rank}'
		out[f'{prefix}.name'] = name
		out[f'{prefix}.pid'] = pid
		out[f'{prefix}.cpu'] = _share(cpu / cores)
		out[f'{prefix}.memory'] = _share(memory)
	return out


class Host(PollingPlugin):
	"""Publishes ``HOST_KEYS``. See the module docstring."""

	keys = HOST_KEYS
	settings = {'interval': 2, 'top': 6}
	settingsSection = 'Host'
	interval = 2

	def __init__(self):
		super().__init__()
		self._counters = Counters()

	@property
	def top(self) -> int:
		return max(0, min(TOP_MAX, int(self.setting('top'))))

	async def onStart(self) -> None:
		psutil.cpu_percent(interval=None)  # the first call only starts the clock

	def fetch(self) -> Dict[str, Any]:
		return readHost(psutil, self._counters, self.top)


__plugin__ = Host
