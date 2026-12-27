"""Small drawn instruments: each shows one reading as ticks, a line or a light, and works on any dashboard.

On a `slab-wall` the lit marks of an instrument also light the glass (`base.Instrument`)."""
from importlib import import_module

#: item type -> (module in this package, class). Kept as names so a dashboard only imports what it uses.
TYPES = {
	'slab-wall': ('wall', 'SlabWall'),
	'slab': ('wall', 'SlabPanel'),
	'tick-ring': ('tickring', 'TickRing'),
	'dial': ('dial', 'Dial'),
	'lamp-scale': ('lampscale', 'LampScale'),
	'tape': ('tape', 'Tape'),
	'trend-word': ('tape', 'TrendWord'),
	'sun-arc': ('sunarc', 'SunArc'),
	'minute-ticks': ('minuteticks', 'MinuteTicks'),
	'outlook': ('outlook', 'Outlook'),
	'week-range': ('weekrange', 'WeekRange'),
	'rain-wave': ('rainwave', 'RainWave'),
	'wind-lines': ('windlines', 'WindLines'),
	'forecast-phrase': ('phrase', 'ForecastPhrase'),
	'sky-picture': ('skypicture', 'SkyPicture'),
}


def itemClass(name: str):
	module, cls = TYPES[name]
	return getattr(import_module(f'{__name__}.{module}'), cls)
