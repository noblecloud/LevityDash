"""Morning dew and morning frost on a cold surface: a small physical model, Qt-free.

Both come from the surface being at or below the air's dew point (or frost point), not from the air itself. This module
answers two questions: what the weather right now would put on a pane (`conditions`), and what a pane that has been
out in it all night carries (`step`, `replay`). It draws nothing: `weatherfeed.py` feeds it, `glassquick.py` and
`GlassEffect.qml` draw what it says.

The air is the 2 m reading. The surface (grass, a window pane) cools below it by long-wave radiation to a clear sky:
most in calm air under a clear sky, nearly nothing under low cloud or in wind. Every coefficient below is a named
constant with where it came from. None of the inputs are indoor readings (the Govee bedroom and terrarium keys).

Words used here for what is on the glass:
  dew         liquid beads, surface above freezing
  hoar        frost grown straight from vapour, feathery, surface went below 0 C while dry
  frozen dew  beads that formed as dew first, then froze
  black frost surface below 0 C but above the frost point: too dry for anything white to form (nothing drawn)
  none        nothing
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Optional, Sequence, Tuple

__all__ = [
	'CMAX', 'Conditions', 'MAX_SPREAD', 'State', 'Weather', 'conditions', 'dewPoint', 'frostPoint',
	'frostPointOf', 'mode', 'replay', 'step',
]

# -- the constants --
# Magnus coefficients, Alduchov & Eskridge (1996), the WMO Guide's recommendation over water and over ice for -45..+60 C.
MAGNUS_WATER = (17.62, 243.12)      # a, b in degrees C for saturation over liquid water
MAGNUS_ICE = (22.46, 272.62)        # a, b in degrees C for saturation over ice
VAPOUR_0C = 6.112                   # hPa, saturation vapour pressure at 0 C (the formula's own reference)

#: How far below the air the surface runs on a clear, calm, fully dark night, degrees C. Night-time grass and glass
#: minimum thermometers sit 3 to 5 K under the 2 m air temperature on clear calm nights (Garratt & Segal 1988, and the
#: ordinary weather-station grass minimum); 4 C is the middle of that.
CMAX = 4.0
#: Exponents in `cooling = CMAX * clear**a * calm**b * night`. Clear-sky cooling falls off faster than linearly as
#: cloud comes in (half cover of low cloud already holds much of the outgoing long wave), so a = 1.5; the wind's
#: mixing is close to linear up to the speed where the inversion is gone, so b = 1.
COOL_CLEAR_EXP = 1.5
COOL_CALM_EXP = 1.0
#: How opaque each cloud layer is to long-wave radiation, 0..1: low stratus nearly a black body, mid-level cloud a
#: little less, thin high cirrus lets most of it through (the usual three-layer long-wave parameterisations).
CLOUD_LOW, CLOUD_MID, CLOUD_HIGH = 1.0, 0.8, 0.25
#: Wind speed at which mechanical mixing has taken the surface inversion away, m/s. Measured radiative-cooling
#: experiments lose the surface excess by about 3 to 4 m/s, and the brief says "> ~3-4 m/s mixes it away".
WIND_MIX = 4.0
#: What the wind is taken to be when there is no reading: calm-ish, and the amount is capped at half.
WIND_ASSUMED = 0.5
#: The sun's altitude at which the surface has cooled as much as it ever does at night (fully dark), degrees.
#: Civil twilight ends at -6 degrees, which is also where the brief puts "a few degrees below the horizon".
NIGHT_FULL_ALT = 6.0
#: Missing cloud readings: assume the sky is half clear ("assume half clear"), and cap the amount at half.
CLEAR_ASSUMED = 0.5
MISSING_CAP = 0.5

#: How far apart air and dew point may be and still let the surface reach the dew point. The surface can cool at
#: most CMAX (~4 K) below the air, so a spread over CMAX + 1 K has no slack left; the table's 12 C / 4 C is 8 K.
MAX_SPREAD = 5.0

#: How far the surface must be under the dew/frost point for full strength: about 2 C for dew (heavier the further
#: under), 2.5 C for frost. Typical dew-point depressions on dew nights are 0.5-2 K.
DEW_DEPOSIT_FULL = 2.0
FROST_DEPOSIT_FULL = 2.5
#: Below this spread (air - dew point, C) the air is taken as saturated (fog); it feeds dew as hard as it can.
FOG_SPREAD = 0.3
FOG_WIND = 1.5
FOG_BOOST = 1.4

#: Growth, per hour at full strength: dew forms over a night (about 3 h to full), hoar builds slowly over hours.
DEW_GROW_PER_H = 0.35
HOAR_GROW_PER_H = 0.22
#: Liquid dew freezes when the surface is at or below 0 C: a thin film ices over within the hour.
FREEZE_PER_H = 1.0
#: Evaporation at night, in still saturated air (multiplied by sun, wind and dryness below), per hour.
EVAP_BASE_PER_H = 0.20
#: How much more sun, wind and dry air speed evaporation: 2.5x at full sun, 0.3 per m/s of wind, 0.8 at a 10 K spread.
EVAP_SUN = 2.5
EVAP_WIND = 0.3
EVAP_DRY = 0.8
#: Shortwave radiation that counts as full sun for evaporation, W/m2 (a clear morning is 300-600).
SUN_FULL_SW = 500.0
#: Sun altitude that counts as full sun when there is no radiation reading, degrees, and the cloud factor (overcast
#: removes 75% of it).
SUN_FULL_ALT = 25.0
SUN_CLOUD_LOSS = 0.75
#: Melting once the surface is above 0 C, per hour: 0.35 at night, up to 3.5x in full sun.
MELT_PER_H = 0.35
MELT_SUN = 2.0
MELT_WIND = 0.15

#: A frozen surface never melts until it is above this (degrees C); at night 0 is the line.
MELT_SURFACE = 0.0
FROST_SURFACE = 0.0
#: Rain faster than this (mm/h) and snow faster than this (cm/h) count as falling now: no new dew or frost.
RAIN_TRACE = 0.05
SNOW_TRACE = 0.02
#: Rain washes liquid off the pane, per hour.
RAIN_WASH_PER_H = 2.0

#: Hysteresis around the dew/frost point, degrees C: a condition must be this far under to start and may wobble this
#: far over before it stops, so a reading that jitters by a tenth does not pop the beads in and out. Inside the band
#: the pane holds what it has. (A slow accumulator alone is not enough: a right-at-the-line signal would still grow
#: on half the samples.)
START_MARGIN = 0.2
STOP_MARGIN = -0.3

#: A liquid film thinner than this (0..1) is a trace, not a bead: it does not count as having passed through the dew
#: stage, and it evaporates to nothing.
LIQUID_TRACE = 0.02
EPSILON = 0.005
#: The longest one `step` will integrate in one go: a gap in the callers' clock is capped here.
MAX_STEP_MINUTES = 24 * 60.0


def _finite(value) -> Optional[float]:
	try:
		number = float(value)
	except (TypeError, ValueError):
		return None
	return number if math.isfinite(number) else None


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
	return low if value < low else high if value > high else value


def _smooth(x: float) -> float:
	x = _clamp(x)
	return x * x * (3.0 - 2.0 * x)


def _saturation(tempC: float, coeffs: Tuple[float, float]) -> float:
	"""Saturation vapour pressure over water or ice at ``tempC``, hPa (Magnus)."""
	a, b = coeffs
	return VAPOUR_0C * math.exp(a * tempC / (b + tempC))


def dewPoint(air: float, humidity: float) -> float:
	"""Dew point in degrees C from the air temperature and relative humidity in percent (Magnus, over water). No dew
	point above the air: a humidity at or over 100% gives the air temperature itself."""
	air, humidity = float(air), _clamp(float(humidity), 0.0, 100.0)
	if humidity <= 0.0:
		return float('-inf')
	a, b = MAGNUS_WATER
	gamma = math.log(humidity / 100.0) + a * air / (b + air)
	return b * gamma / (a - gamma)


def frostPoint(air: float, humidity: float) -> float:
	"""Frost point (the dew point over ice) in degrees C from the air temperature and relative humidity in percent."""
	air, humidity = float(air), _clamp(float(humidity), 0.0, 100.0)
	if humidity <= 0.0:
		return float('-inf')
	a, b = MAGNUS_ICE
	gamma = math.log(humidity / 100.0) + a * air / (b + air)
	return b * gamma / (a - gamma)


def humidityOf(air: float, dewPointC: float) -> float:
	"""Relative humidity per cent from the air temperature and the dew point (over water, so it is consistent with
	`dewPoint`)."""
	return _clamp(100.0 * _saturation(dewPointC, MAGNUS_WATER) / _saturation(air, MAGNUS_WATER), 0.01, 100.0)


def frostPointOf(air: float, dewPointC: float) -> float:
	"""Frost point from the air temperature and a dew point reading: the dew point is a vapour pressure, and the
	frost point is where ice sees that same pressure. It is a little warmer than the dew point below freezing."""
	return frostPoint(air, humidityOf(air, dewPointC))


@dataclass(frozen=True)
class Weather:
	"""One look at the weather outside. Any field may be None (no reading). Air in C, humidity %, cloud layers %, wind
	m/s, surface C (a measured or modelled surface), shortwave W/m2, sun altitude degrees, rain mm/h, snowfall cm/h."""
	air: Optional[float] = None
	humidity: Optional[float] = None
	dewPoint: Optional[float] = None
	cloudLow: Optional[float] = None
	cloudMid: Optional[float] = None
	cloudHigh: Optional[float] = None
	cloudCover: Optional[float] = None
	wind: Optional[float] = None
	surface: Optional[float] = None
	shortwave: Optional[float] = None
	sunAltitude: Optional[float] = None
	rain: Optional[float] = None
	snowfall: Optional[float] = None

	def at(self, **changes) -> 'Weather':
		return replace(self, **changes)


@dataclass(frozen=True)
class Conditions:
	"""What the weather right now says, before any history is considered."""
	verdict: str = 'none'           # 'dew', 'hoar', 'black frost' or 'none'
	reason: str = ''
	air: Optional[float] = None
	dewPoint: Optional[float] = None
	frostPoint: Optional[float] = None
	surface: Optional[float] = None
	surfaceEstimated: bool = True
	spread: Optional[float] = None
	clear: float = 0.0              # 1 - effective cloud cover, 0..1; CLEAR_ASSUMED without a reading
	cloud: Optional[float] = None   # effective cloud cover 0..1, None without a reading
	wind: Optional[float] = None    # m/s, WIND_ASSUMED without a reading
	cap: float = 1.0                # 0.5 when cloud or wind was missing
	capped: Tuple[str, ...] = ()    # names of the inputs that were missing
	saturated: bool = False         # fog / spread ~ 0 with light wind
	sun: float = 0.0                # 0..1 how much sun there is for evaporation
	dry: float = 0.0                # 0..1 how dry the air is
	deposit: float = 0.0            # 0..1 instantaneous strength (already capped)
	growthPerHour: float = 0.0      # deposit times the growth rate
	evaporation: float = 1.0        # multiplier on EVAP_BASE_PER_H
	melt: float = 1.0               # multiplier on MELT_PER_H once the surface is above 0
	rain: bool = False
	snow: bool = False


def conditions(weather: Weather) -> Conditions:
	"""The instantaneous reading: surface (measured, else estimated), dew point, frost point and the verdict. Pure
	function of the weather, no history: `step` adds hysteresis and the accumulation."""
	air = _finite(weather.air)
	if air is None:
		return Conditions(reason='no air temperature: nothing dew or frost can be decided')
	dew = _finite(weather.dewPoint)
	humidity = _finite(weather.humidity)
	rh = None
	if humidity is not None:
		rh = _clamp(humidity, 0.01, 100.0)
	if dew is None:
		if humidity is None:
			return Conditions(air=air, reason='no dew point reading and no humidity to work one out from')
		dew = dewPoint(air, rh)
	if rh is None:
		rh = humidityOf(air, dew)
	frost = frostPoint(air, rh)

	# -- cloud: low and mid block the long wave, high cirrus lets most of it through --
	low, mid, high, cover = (_finite(weather.cloudLow), _finite(weather.cloudMid), _finite(weather.cloudHigh), _finite(weather.cloudCover))
	cap, capped = 1.0, []
	cloud: Optional[float]
	if low is not None or mid is not None or high is not None:
		transmit = 1.0
		if low is not None:
			transmit *= 1.0 - CLOUD_LOW * _clamp(low / 100.0)
		if mid is not None:
			transmit *= 1.0 - CLOUD_MID * _clamp(mid / 100.0)
		if high is not None:
			transmit *= 1.0 - CLOUD_HIGH * _clamp(high / 100.0)
		# Only high cloud known is not enough to know the sky: fall back to the total if there is one.
		if low is None and mid is None and cover is not None:
			transmit = 1.0 - CLOUD_MID * _clamp(cover / 100.0)
		elif low is None and mid is None:
			transmit = CLEAR_ASSUMED
			cap, capped = min(cap, MISSING_CAP), [*capped, 'cloud']
		cloud = _clamp(1.0 - transmit)
	elif cover is not None:
		cloud = _clamp(CLOUD_MID * cover / 100.0)
	else:
		cloud = None
		cap, capped = min(cap, MISSING_CAP), [*capped, 'cloud']
	clear = 1.0 - cloud if cloud is not None else CLEAR_ASSUMED

	# -- wind --
	windValue = _finite(weather.wind)
	windKnown = windValue is not None
	wind = windValue if windKnown else WIND_ASSUMED
	if not windKnown:
		cap, capped = min(cap, MISSING_CAP), [*capped, 'wind']
	wind = max(0.0, wind)

	# -- sun and night --
	sunAlt = _finite(weather.sunAltitude)
	shortwave = _finite(weather.shortwave)
	if sunAlt is not None:
		night = _smooth(-sunAlt / NIGHT_FULL_ALT)
	elif shortwave is not None:
		night = 1.0 - _clamp(shortwave / 20.0)
	else:
		night = 0.0   # no sun information: no radiative cooling is estimated

	# -- surface temperature: a published one wins, else air minus radiative cooling --
	measured = _finite(weather.surface)
	if measured is not None:
		surface, estimated = measured, False
	else:
		calm = _smooth(1.0 - wind / WIND_MIX)
		cooling = CMAX * clear ** COOL_CLEAR_EXP * calm ** COOL_CALM_EXP * night
		surface, estimated = air - cooling, True

	# -- sun for evaporation, dryness --
	if shortwave is not None:
		sun = _clamp(shortwave / SUN_FULL_SW)
	elif sunAlt is not None:
		sun = _clamp(sunAlt / SUN_FULL_ALT) * (1.0 - SUN_CLOUD_LOSS * (1.0 - clear)) if sunAlt > 0 else 0.0
	else:
		sun = 0.0
	spread = air - dew
	if spread < 0.0:
		spread = 0.0
	dry = _clamp((spread - 1.0) / 9.0)
	saturated = spread <= FOG_SPREAD and wind < FOG_WIND

	rain = (_finite(weather.rain) or 0.0) > RAIN_TRACE
	snow = (_finite(weather.snowfall) or 0.0) > SNOW_TRACE

	evaporation = (1.0 + EVAP_SUN * sun) * (1.0 + EVAP_WIND * wind) * (1.0 + EVAP_DRY * dry)
	melt = (1.0 + MELT_SUN * sun) * (1.0 + MELT_WIND * wind)

	# -- moisture: how much water the air holds for the surface to take --
	if saturated:
		wet = 1.0
	elif spread <= 1.0:
		wet = 1.0
	else:
		wet = _clamp(1.0 - (spread - 1.0) / (MAX_SPREAD - 1.0), 0.15, 1.0)

	base = dict(air=air, dewPoint=dew, frostPoint=frost, surface=surface, surfaceEstimated=estimated, spread=spread, clear=clear,
	            cloud=cloud, wind=wind, cap=cap, capped=tuple(capped), saturated=saturated, sun=sun, dry=dry,
	            evaporation=evaporation, melt=melt, rain=rain, snow=snow)
	caps = ''.join(f'; no {name}: capped at {MISSING_CAP:g}' for name in capped)

	if rain:
		return Conditions(verdict='none', reason='rain is falling: the rain on the glass has it' + caps, **base)
	if snow:
		return Conditions(verdict='none', reason='snow is falling: no new frost' + caps, **base)
	if surface <= FROST_SURFACE:
		# Below freezing the frost point decides: a surface under 0 C that is still above it is black frost, however
		# large the spread, and says so rather than "too dry".
		margin = frost - surface
		if margin >= 0.0:
			strength = _clamp(margin / FROST_DEPOSIT_FULL) * wet
			return Conditions(verdict='hoar', reason=f'surface {surface:.1f} C is at or below the frost point {frost:.1f} C' + caps,
			                  deposit=strength * cap, growthPerHour=HOAR_GROW_PER_H * strength * cap, **base)
		return Conditions(verdict='black frost', reason=f'black frost: surface {surface:.1f} C is below 0 but above the frost point {frost:.1f} C, too dry for frost' + caps,
		                  deposit=0.0, growthPerHour=0.0, **base)

	if spread > MAX_SPREAD:
		return Conditions(verdict='none', reason=f'air too dry: air is {spread:.1f} C warmer than its dew point (more than {MAX_SPREAD:g} C)' + caps, **base)

	margin = dew - surface
	if margin >= 0.0:
		strength = _clamp(margin / DEW_DEPOSIT_FULL) * wet
		why = f'surface {surface:.1f} C is at or below the dew point {dew:.1f} C'
		if saturated:
			why += ' (air saturated)'
		return Conditions(verdict='dew', reason=why + caps, deposit=strength * cap, growthPerHour=DEW_GROW_PER_H * strength * cap, **base)
	return Conditions(verdict='none', reason=f'surface {surface:.1f} C is {surface - dew:.1f} C above the dew point {dew:.1f} C' + caps,
	                  deposit=0.0, growthPerHour=0.0, **base)


@dataclass(frozen=True)
class State:
	"""What a pane carries after the weather so far. `water` is all the condensation on it (0..1, liquid and frozen),
	`ice` the frozen part; `frozenFromDew` remembers that beads formed first and then froze; `stage` is the hysteresis
	latch ('none', 'dew' or 'frost'); `minutes` how much weather has been stepped in, `belowMinutes` how long the
	surface has been under the frost point."""
	water: float = 0.0
	ice: float = 0.0
	frozenFromDew: bool = False
	stage: str = 'none'
	minutes: float = 0.0
	belowMinutes: float = 0.0

	@property
	def liquid(self) -> float:
		return max(0.0, self.water - self.ice)


def mode(state: State, cond: Optional[Conditions] = None) -> str:
	"""What is on the pane: 'hoar', 'frozen dew', 'dew', 'black frost' (nothing drawn) or 'none'."""
	if state.ice > EPSILON:
		return 'frozen dew' if state.frozenFromDew else 'hoar'
	if state.liquid > EPSILON:
		return 'dew'
	if cond is not None and cond.verdict == 'black frost':
		return 'black frost'
	return 'none'


def step(state: Optional[State], weather: Weather, minutes: float) -> State:
	"""Advance a pane by ``minutes`` of ``weather``: grow, freeze, melt, evaporate, with hysteresis on the dew/frost
	point so a jittering reading does not pop the look in and out."""
	if state is None:
		state = State()
	minutes = max(0.0, min(float(minutes or 0.0), MAX_STEP_MINUTES))
	if minutes <= 0.0:
		return state
	c = conditions(weather)
	if c.air is None or c.dewPoint is None or c.surface is None:
		return state
	dt = minutes / 60.0
	surface = c.surface
	water, ice, frozenFromDew, stage = state.water, state.ice, state.frozenFromDew, state.stage

	if c.rain:
		# Rain washes liquid dew away; ice stays (snow and ice weather is handled below, rain on ice is brief).
		liquid = max(0.0, water - ice - RAIN_WASH_PER_H * dt)
		water = ice + liquid
		if water <= EPSILON and ice <= EPSILON:
			water = ice = 0.0
			frozenFromDew = False
		return State(min(1.0, water), min(1.0, ice), frozenFromDew, 'none', state.minutes + minutes, state.belowMinutes)
	if c.snow:
		# Snowing: no new dew or frost; what is already frozen stays where it is.
		return State(water, ice, frozenFromDew, 'none', state.minutes + minutes, state.belowMinutes)

	# -- what is already on the glass: freeze below 0, melt above 0 --
	if surface <= FROST_SURFACE:
		liquid = water - ice
		if liquid > EPSILON:
			freeze = min(liquid, FREEZE_PER_H * dt)
			if liquid > LIQUID_TRACE:
				frozenFromDew = True
			ice += freeze
			water = ice + max(0.0, liquid - freeze)
		if stage == 'dew':
			stage = 'frost' if (ice > EPSILON or c.frostPoint - surface >= STOP_MARGIN) else 'none'
	elif surface > MELT_SURFACE:
		if ice > EPSILON:
			melt = min(ice, MELT_PER_H * c.melt * dt)
			ice -= melt
			if ice <= EPSILON:
				ice = 0.0
			# the meltwater is liquid now; `water` is unchanged, so `liquid` grows as `ice` falls
		if stage == 'frost':
			stage = 'dew' if ((water - ice) > EPSILON or c.dewPoint - surface >= STOP_MARGIN) else 'none'
		if water <= EPSILON:
			frozenFromDew = False

	# -- deposit --
	depositing = holding = False
	if surface > FROST_SURFACE:
		margin = c.dewPoint - surface
		allowed = not c.rain and not c.snow and c.spread <= MAX_SPREAD
		threshold = STOP_MARGIN if stage == 'dew' else START_MARGIN
		if allowed and margin >= threshold:
			strength = c.deposit
			if margin >= START_MARGIN and strength > 0.0:
				liquid = water - ice
				grow = DEW_GROW_PER_H * strength * c.cap * dt * (FOG_BOOST if c.saturated else 1.0)
				liquid = min(1.0 - ice, liquid + grow)
				water = min(1.0, ice + liquid)
				depositing = True
				stage = 'dew'
			else:
				holding = stage == 'dew'   # inside the hysteresis band: hold what is there
		elif not allowed or margin < STOP_MARGIN:
			stage = 'none' if stage == 'dew' else stage
	else:
		margin = c.frostPoint - surface
		allowed = not c.rain and not c.snow and c.spread <= MAX_SPREAD
		threshold = STOP_MARGIN if stage == 'frost' else START_MARGIN
		if allowed and margin >= threshold:
			strength = c.deposit
			if margin >= START_MARGIN and strength > 0.0:
				grow = HOAR_GROW_PER_H * strength * c.cap * dt * (FOG_BOOST if c.saturated else 1.0)
				ice = min(1.0, ice + grow)
				water = min(1.0, max(water, ice))
				depositing = True
				stage = 'frost'
		elif margin < STOP_MARGIN and water <= EPSILON:
			stage = 'none'
		# below 0 C frost does not evaporate: "with no sun and air still under 0 C it never leaves"

	# -- evaporation of liquid dew when not depositing; frost melts to wet first and dries after ("first it turns to wet,
	# clear beads, then evaporates"), so no liquid evaporates while there is still ice on the pane --
	if surface > FROST_SURFACE and not depositing and not holding and ice <= EPSILON:
		liquid = water - ice
		if liquid > 0.0:
			liquid = max(0.0, liquid - EVAP_BASE_PER_H * c.evaporation * dt)
			water = min(1.0, ice + liquid)

	# Clear only what is left over and not growing: a step as short as a minute adds less than EPSILON to a slow
	# deposit (hoar at full strength is 0.22/60 = 0.0037 a minute), and zeroing that would stop it ever building.
	if water <= EPSILON and ice <= EPSILON and not depositing:
		water = ice = 0.0
		frozenFromDew = False
		stage = 'none'
	if water < ice:
		water = ice
	below = state.belowMinutes + (minutes if surface <= c.frostPoint else 0.0)
	return State(min(1.0, water), min(1.0, ice), frozenFromDew, stage, state.minutes + minutes, below)


def replay(readings: Sequence[Tuple[datetime, Weather]], state: Optional[State] = None, start: Optional[datetime] = None,
           until: Optional[datetime] = None) -> State:
	"""Step a fresh pane through a run of history `(when, Weather)`, oldest first: what it would carry now. A gap
	longer than one step is integrated in one go (the last reading stands), and the clock never runs backwards."""
	state = state or State()
	rows = sorted(((t, w) for t, w in readings if w is not None), key=lambda row: row[0])
	if not rows:
		return state
	clock = start or rows[0][0]
	lastWeather = None
	for when, weather in rows:
		if when < clock:
			continue
		state = step(state, weather, (when - clock).total_seconds() / 60.0)
		clock, lastWeather = when, weather
	if until is not None and until > clock and lastWeather is not None:
		state = step(state, lastWeather, (until - clock).total_seconds() / 60.0)
	return state
