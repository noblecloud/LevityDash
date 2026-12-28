"""Made-up, slowly changing values for things that are not weather. Off by default.

The gauge showcase (``docs/design-references/gauge-showcase.levity``) shows
dials a weather feed cannot fill: a speedometer, a tachometer, CPU load, a heart
rate, a power meter that goes negative. This plugin publishes plausible values
for those, so a dashboard design has live data to move against.

**It is off until you turn it on.** The plugin always loads, and its config file
``Mock.toml`` starts with ``enabled = false``. To use it, set this in
``<config dir>/plugins/Mock.toml``:

	[plugin]
	enabled = true

Then restart. The values come from the plugin's own thread, so the same
plugin works in ``mode=live`` and in a headless backend that a remote frontend
connects to (``mode=remote``): the frontend gets them over the wire like any
other source.

The ``[Mock]`` section sets how often values change:

	[Mock]
	interval = 2

Every key is a base value plus a slow sine wave plus a little noise, so a dial
drifts instead of jumping. Keys, units and ranges are in ``MOCK_KEYS`` below.
"""
import math
import random
import time
from typing import Dict

from LevityDash.lib.plugins.api import Key, PollingPlugin

#: ``key: {unit, base, swing, period, noise, min, max, title}``.
#: ``base`` is the middle value, ``swing`` the sine amplitude, ``period`` its
#: length in seconds and ``noise`` the random jitter. Values stay within ``min``..``max``.
MOCK_KEYS: Dict[str, dict] = {
	'system.cpu.usage':             dict(unit='%', base=38, swing=22, period=95, noise=4, min=2, max=99, title='CPU'),
	'system.memory.usage':          dict(unit='%', base=61, swing=8, period=300, noise=0.6, min=5, max=99, title='Memory'),
	'system.disk.usage':            dict(unit='%', base=72, swing=1.5, period=900, noise=0.1, min=5, max=99, title='Disk'),
	'system.cpu.temperature':       dict(unit='c', base=58, swing=14, period=110, noise=1.5, min=30, max=95, title='CPU temperature'),
	'system.network.down':          dict(unit='int', base=420, swing=380, period=47, noise=60, min=0, max=1000, title='Download'),
	'vehicle.speed.speed':          dict(unit='int', base=62, swing=38, period=70, noise=1.5, min=0, max=140, title='Speed'),
	'vehicle.engine.rpm':           dict(unit='int', base=3100, swing=2300, period=70, noise=80, min=700, max=7800, title='Engine speed'),
	'vehicle.engine.coolant':       dict(unit='c', base=92, swing=4, period=240, noise=0.4, min=60, max=120, title='Coolant'),
	'vehicle.fuel.level':           dict(unit='%', base=46, swing=40, period=1200, noise=0.2, min=3, max=100, title='Fuel'),
	'power.battery.level':          dict(unit='%', base=64, swing=30, period=1500, noise=0.2, min=2, max=100, title='Battery'),
	'power.grid.net':               dict(unit='int', base=150, swing=2400, period=130, noise=60, min=-3000, max=3000, title='Grid power'),
	'power.solar.output':           dict(unit='int', base=2400, swing=1800, period=210, noise=70, min=0, max=5000, title='Solar'),
	'health.heart.rate':            dict(unit='int', base=96, swing=46, period=85, noise=2.5, min=48, max=190, title='Heart rate'),
	'health.activity.move':         dict(unit='%', base=68, swing=24, period=1400, noise=0.1, min=0, max=100, title='Move'),
	'health.activity.exercise':     dict(unit='%', base=44, swing=24, period=1400, noise=0.1, min=0, max=100, title='Exercise'),
	'health.activity.stand':        dict(unit='%', base=80, swing=14, period=1400, noise=0.1, min=0, max=100, title='Stand'),
	'environment.airQuality.index': dict(unit='int', base=62, swing=48, period=260, noise=3, min=0, max=300, title='Air quality', type='AQI', description='US air quality index'),
	'home.thermostat.setpoint':     dict(unit='f', base=71, swing=0, period=1, noise=0, min=60, max=80, title='Setpoint'),
	'home.thermostat.temperature':  dict(unit='f', base=69.5, swing=2.5, period=420, noise=0.1, min=55, max=85, title='Room temperature'),
	'time.timer.seconds':           dict(unit='int', base=0, swing=0, period=60, noise=0, min=0, max=60, title='Timer'),
	# Smart home cards (EV charger, energy, water, washer).
	# kW, kWh and litres have no unit type yet, so they are plain numbers: a card
	# adds the unit text with `unit-string` or a static label.
	'ev.charge.level':              dict(unit='%', base=65, swing=14, period=1800, noise=0.1, min=5, max=100, title='EV charge'),
	'ev.charge.rate':               dict(unit='int', base=7.4, swing=0.9, period=240, noise=0.1, min=0, max=11, title='Charge rate'),
	'ev.charge.added':              dict(unit='int', base=14, swing=9, period=1800, noise=0.05, min=0, max=40, title='Energy added'),
	'ev.charge.range':              dict(unit='km', base=313, swing=40, period=1800, noise=0.5, min=20, max=480, title='Range'),
	'home.water.today':             dict(unit='int', base=184, swing=55, period=1500, noise=0.5, min=0, max=400, title='Water today'),
	'home.washer.minutes':          dict(unit='min', base=23, swing=18, period=900, noise=0, min=1, max=60, title='Washer remaining'),
	'power.energy.net':             dict(unit='int', base=3.8, swing=5.6, period=420, noise=0.15, min=-10, max=10, title='Grid exchange'),
	'power.energy.solar':           dict(unit='int', base=3.3, swing=1.6, period=360, noise=0.1, min=0, max=8, title='Solar power'),
	'power.energy.house':           dict(unit='int', base=1.2, swing=0.6, period=150, noise=0.1, min=0.2, max=4, title='House power'),
	'power.energy.car':             dict(unit='int', base=7.4, swing=0.8, period=240, noise=0.1, min=0, max=11, title='Car power'),
	'power.energy.today':           dict(unit='int', base=18.6, swing=5, period=2400, noise=0.05, min=0, max=40, title='Energy made today'),
}


def mockValue(key: str, spec: dict, now: float, phase: float = 0.0) -> float:
	"""One key's value at ``now`` seconds. Pure, so a test can call it."""
	if key == 'time.timer.seconds':
		return round(now % spec['period'], 1)
	wave = spec['swing'] * math.sin(2 * math.pi * now / spec['period'] + phase)
	value = spec['base'] + wave + random.uniform(-spec['noise'], spec['noise'])
	return round(min(spec['max'], max(spec['min'], value)), 3)


class Mock(PollingPlugin):
	"""Publishes ``MOCK_KEYS``. See the module docstring."""

	keys = {key: Key(spec['unit'], spec['title'], spec.get('type'), spec.get('description')) for key, spec in MOCK_KEYS.items()}
	settings = {'interval': 2}
	settingsSection = 'Mock'
	interval = 2
	minInterval = 0.2

	def __init__(self):
		super().__init__()
		self._phases = {key: random.uniform(0, 2 * math.pi) for key in MOCK_KEYS}

	async def fetch(self) -> Dict[str, float]:
		now = time.time()
		return {key: mockValue(key, spec, now, self._phases[key]) for key, spec in MOCK_KEYS.items()}


__plugin__ = Mock
