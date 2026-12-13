"""Wingspan and engine count by ICAO aircraft type, for drawing contrails (Qt-free).

The Aircraft plugin publishes ``aircraft.N.type`` (the ICAO type designator from ADS-B, ``B738``) and
``.category`` (the emitter category, ``A3``). A contrail starts as one line per engine; within seconds the
exhaust is wound into the two wingtip vortices, which sit about pi/4 of the wingspan apart. So the span sets
the gap between the two lines and the engine count how many lines a fresh trail has.
"""

#: ICAO type designator -> (wingspan m, engines). Common airliners, freighters and military jets.
TYPES = {
	**dict.fromkeys(('B737', 'B738', 'B739', 'B38M', 'B39M', 'B3XM'), (35.9, 2)),
	**dict.fromkeys(('A319', 'A320', 'A321', 'A19N', 'A20N', 'A21N'), (35.8, 2)),
	**dict.fromkeys(('BCS1', 'BCS3'), (35.1, 2)),
	**dict.fromkeys(('E170', 'E175', 'E75L', 'E75S'), (26.0, 2)),
	**dict.fromkeys(('E190', 'E195', 'E290', 'E295'), (28.7, 2)),
	**dict.fromkeys(('CRJ2', 'CRJ7', 'CRJ9', 'CRJX'), (24.9, 2)),
	'B752': (38.1, 2), 'B753': (38.1, 2), 'B762': (47.6, 2), 'B763': (47.6, 2), 'B764': (51.9, 2),
	**dict.fromkeys(('B772', 'B77L', 'B77W', 'B773'), (64.8, 2)),
	**dict.fromkeys(('B778', 'B779'), (71.8, 2)),
	**dict.fromkeys(('B788', 'B789', 'B78X'), (60.1, 2)),
	**dict.fromkeys(('A332', 'A333', 'A338', 'A339'), (60.3, 2)),
	**dict.fromkeys(('A359', 'A35K'), (64.8, 2)),
	**dict.fromkeys(('A342', 'A343', 'A345', 'A346'), (63.5, 4)),
	**dict.fromkeys(('B744', 'B748', 'B74F'), (68.4, 4)),
	'A388': (79.8, 4), 'A124': (73.3, 4), 'A400': (42.4, 4),
	'C17': (51.8, 4), 'C5M': (67.9, 4), 'K35R': (39.9, 4), 'KC46': (47.6, 2), 'E3TF': (44.4, 4),
	'B52': (56.4, 8), 'GLF6': (30.4, 2), 'GLEX': (28.7, 2), 'C68A': (22.0, 2),
}

#: ADS-B emitter category -> (wingspan m, engines), when the type is unknown.
CATEGORIES = {'A1': (11.0, 1), 'A2': (20.0, 2), 'A3': (34.0, 2), 'A4': (38.0, 2), 'A5': (62.0, 2), 'A6': (10.0, 1)}


def airframe(type_: str = '', category: str = '') -> tuple[float, int]:
	"""(wingspan m, engines) for a type designator, else its category, else a narrow-body airliner."""
	return TYPES.get((type_ or '').strip().upper()) or CATEGORIES.get((category or '').strip().upper()) or (35.0, 2)


def persistence(altitude_km: float, humid: float = 0.5) -> float:
	"""Seconds a contrail lasts at this height. Below about 8 km the air is usually too warm for one to
	form at all (the Schmidt-Appleman limit); higher and colder they last longer, much longer in air that is
	near ice saturation (`humid` 0..1)."""
	if altitude_km < 7.5:
		return 0.0
	cold = min(1.0, (altitude_km - 7.5) / 3.5)
	return (8.0 + 100.0 * cold) * (0.3 + 6.0 * humid ** 2)


def spreadFrom(humid: float) -> float:
	"""The width multiplier of a trail when only the constant `contrail-humidity` (0..1) is known: 1 (thin, however long it lasts) until
	the air is nearly ice-saturated, then 1.2 to 3 (a spreading band, what `upperair.look` gives for supersaturated air). Rare by design."""
	return 1.0 if humid < 0.85 else 1.2 + 1.8 * min(1.0, (humid - 0.85) / 0.15)
