"""A small physical atmosphere: the colour of the sun and of the dome seen from a cloud layer. Pure Python, no Qt.

This is the Python mirror of the `air*` functions in `canvas/shaders/clouds.frag` (the cloud shader), which light the
sky, the clouds, the contrails and the haze from one place; ``[Sky] cloud-atmosphere`` turns it on. Change one, change both.
`lib/light.py` takes the same colours for the glass rim and the text shadows when the setting is on.

Model (our own derivation from the published physics, no code or data of another project):

* A spherical planet with a thin shell of air whose density falls off exponentially with height, the standard
  single-scattering atmosphere of Bruneton and Neyret (2008, "Precomputed Atmospheric Scattering", Computer Graphics Forum 27(4)) and of
  Hillaire (2020, "A Scalable and Production Ready Sky and Atmosphere Rendering Technique", Computer Graphics Forum 39(4)).
  Three constituents: Rayleigh scattering (air molecules, scale height 8 km), Mie scattering (aerosols, scale height 1.2 km, which also absorbs a
  little) and ozone (pure absorption, a tent-shaped layer around 25 km that takes red and green out of a low sun and keeps twilight blue).
* The sun's light at a point is its top-of-atmosphere light times the transmittance ``exp(-optical depth)`` along the ray towards the sun,
  the optical depth being the integral of the extinction coefficient over that ray (Beer-Lambert). On a sphere the ray is a straight line whose
  height above the ground is ``sqrt(r0^2 + 2 r0 mu s + s^2) - R``; it is cut off by the Earth when it points below the limb.
* The sky is the single scattering of that light into the view (Hillaire 2020, eq. 1 to 3 without the ground), with the Rayleigh phase function
  and a Henyey-Greenstein lobe for Mie; multiple scattering is added the way Hillaire does it, as a share of an isotropic term,
  ``L2 / (1 - f)`` (with the transfer ``f`` set by us).
* Sky light on a layer (for the clouds' ambient) is taken from the single column straight up, which stands in for the sky's irradiance.

Units: km. Colours are linear RGB, red, green, blue sampled at three wavelengths.
"""
from __future__ import annotations

import math

__all__ = ['packWind', 'unpackWind', 'sunlight', 'skylight', 'transmittance', 'opticalDepth', 'elevationSine', 'TURBIDITY', 'SUN_REACH', 'SUN_WHITE', 'LAYER_ALT',
           'SKY_WHITE', 'SKY_GAIN', 'WAVELENGTHS', 'RAYLEIGH', 'OZONE', 'MIE_SCATTER', 'MIE_EXTINCT']

#: The planet: the Earth's mean radius (km), and the height at which we stop counting air (km). Above 80 km there is no air to speak of
#: (the optical depth above it is below 1e-5) and ozone, the highest constituent, is gone by 40 km.
PLANET_R = 6360.0
AIR_TOP = 80.0

#: The wavelengths we sample (nm) for the red, green and blue channels: 680, 550 and 440, the usual centres of linear-sRGB primaries for rendering.
WAVELENGTHS = (680.0, 550.0, 440.0)
#: Rayleigh scattering of the air at sea level (1/km). Derivation: for molecules much smaller than the wavelength
#: ``beta = 8 pi^3 (n^2 - 1)^2 / (3 N lambda^4) * F`` with n - 1 = 2.93e-4 (air at 550 nm), N = 2.55e25 molecules per m^3 and the King factor F = 1.05
#: gives 12.8e-3 /km at 550 nm. We round the green channel up to 13.5e-3 /km (a dry, slightly denser column, and the value the literature
#: uses), and the other two follow the 1/lambda^4 law: 13.5e-3 * (550/680)^4 = 5.78e-3 and 13.5e-3 * (550/440)^4 = 32.96e-3.
_BETA_R_550 = 13.5e-3
RAYLEIGH = tuple(round(_BETA_R_550 * (550.0 / w) ** 4, 6) for w in WAVELENGTHS)
RAYLEIGH_H = 8.0   # km: p(h) = exp(-h / 8), the pressure scale height kT / (m g) of air at about 270 K
#: Aerosol (Mie) scattering, 1/km at sea level, grey (nearly independent of wavelength), clear to moderately hazy air; it also absorbs a ninth of what it
#: scatters (single scattering albedo 0.9, so extinction is 1.11 times the scattering). Scale height 1.2 km: aerosols hug the ground.
MIE_SCATTER = 3.996e-3
MIE_EXTINCT = MIE_SCATTER * 1.11
MIE_H = 1.2
MIE_G = 0.8        # the forward lobe of the Henyey-Greenstein phase function
#: Ozone: absorption only, 1/km at its peak (the centre of a tent that is 25 km high and 15 km either side), per colour. Its Chappuis band sits in
#: the green and the red, which is why the zenith sky stays blue after sunset.
OZONE = (0.65e-3, 1.881e-3, 0.085e-3)
OZONE_CENTRE, OZONE_HALF = 25.0, 15.0

#: How hazy the air is: a multiplier on the Mie density. 1 is the clear to lightly hazy air above; a humid, polluted day is 3 to 6.
TURBIDITY = 1.0
#: Sun rays: ten steps of optical depth, then, for each of the dome's column steps (5 of them), three.
SUN_STEPS, COLUMN_STEPS, COLUMN_SUN_STEPS = 10, 5, 3
#: The layers we look at lie tens of km towards the sun from where we stand, where it is a little higher, and the air bends its rays by half a degree at the horizon.
#: Together this lifts the sun by about this many degrees for a cloud layer (and it is why the top of a layer keeps the sun longer than its base). Ours: a fudge
#: that sets how long the clouds stay lit after the sun has set on the ground (about -3.5 degrees at 4 km, a little later for cirrus).
SUN_REACH = 2.0
#: The roughness of the horizon (and the sun's disc), in sine of the angle: how wide the sun fades behind the limb.
LIMB_SOFT = 0.012
#: The height a layer's dome is taken at, for every layer (km), and the layer the sun colour is quoted for by default.
LAYER_ALT = 3.0
#: The sun, scaled by the brightest channel of a clear sky at sea level with the sun overhead, so a high sun is "1" (the old, hand-tuned brightness). Filled in below.
SUN_WHITE = 0.9416
#: The sky light is the zenith column times this gain, chosen so that with the sun at 60 degrees on a layer at `LAYER_ALT` it has the luminance the shader's hand-tuned dome had
#: (0.52, 0.64, 0.88: 0.632), so the clouds' shading keeps the brightness it was balanced for.
SKY_GAIN = 71.27
#: The sky's colour with the sun 60 degrees up on a layer at `LAYER_ALT` (what the shader divides by to get the sky's relative twilight).
SKY_WHITE = (0.4478, 0.6405, 1.0901)
#: Multiple scattering: the share of light scattered again, ``f`` in Hillaire's ``L2 / (1 - f)``; we take 0.3 for Earth's air and a ground that reflects 0.3.
MS_TRANSFER = 0.3
#: The hemisphere's mean is whiter than the zenith column, which is its bluest part (the sky near the horizon looks through so much air that it nearly saturates to white):
#: we turn the column this share of the way to its own grey. Ours, a stand-in for integrating the whole dome.
SKY_WHITENING = 0.45
#: The sky on the sun's side stands in less of the Earth's shadow than the zenith does: the column is blended with one for a sun this many degrees higher.
SKY_LIFT, SKY_LIFT_SHARE = 6.0, 0.3


def _smooth(a: float, b: float, x: float) -> float:
	t = min(1.0, max(0.0, (x - a) / (b - a)))
	return t * t * (3.0 - 2.0 * t)


def densityShapes(h: float):
	"""The three constituents' density at height `h` (km) as a share of their sea-level density: ``(rayleigh, mie, ozone)``."""
	return math.exp(-h / RAYLEIGH_H), math.exp(-h / MIE_H), max(0.0, 1.0 - abs(h - OZONE_CENTRE) / OZONE_HALF)


def _extinction(h: float, turb: float):
	r, m, o = densityShapes(h)
	return tuple(RAYLEIGH[c] * r + MIE_EXTINCT * turb * m + OZONE[c] * o for c in range(3))


def _toTop(h: float, mu: float) -> float:
	"""Length of the straight ray that leaves height `h` with the sine of elevation `mu` up to the top of the air: the positive root of
	``(R + h + mu s)^2 + (1 - mu^2) s^2... = (R + top)^2``, i.e. ``s^2 + 2 r0 mu s - (rt^2 - r0^2) = 0`` with r0 = R + h and rt = R + top."""
	r0, rt = PLANET_R + h, PLANET_R + AIR_TOP
	return -r0 * mu + math.sqrt(r0 * r0 * mu * mu + rt * rt - r0 * r0)


def _heightAt(h: float, mu: float, s: float) -> float:
	"""Height of the point `s` km along the ray from height `h` going `mu`: ``|r0 + s (mu, sqrt(1-mu^2))| - R`` written so it does not cancel."""
	r0 = PLANET_R + h
	return max((s * s + 2.0 * r0 * mu * s) / (math.sqrt(r0 * r0 + 2.0 * r0 * mu * s + s * s) + r0) + h, 0.0)


def _limb(h: float) -> float:
	"""Sine of the elevation of the horizon seen from height `h` (negative): below it the Earth is in the way, ``-sqrt(h (2R + h)) / (R + h)``."""
	return -math.sqrt(h * (2.0 * PLANET_R + h)) / (PLANET_R + h)


def opticalDepth(h: float, mu: float, turb: float = TURBIDITY, steps: int = SUN_STEPS):
	"""Integral of the extinction coefficient along a ray that leaves height `h` km with the sine of elevation `mu`, to the top of the air:
	one number per colour channel. Midpoint rule on `steps` pieces whose ends lie at ``(k / steps)^3`` of the ray, so the thick air near the start gets the
	short pieces (the first piece of a grazing ray from 4 km is about a kilometre long, the last one 300)."""
	h = min(max(h, 0.0), AIR_TOP - 0.01)
	total = _toTop(h, mu)
	od = [0.0, 0.0, 0.0]
	for k in range(steps):
		s0, s1 = total * (k / steps) ** 3, total * ((k + 1) / steps) ** 3
		ext = _extinction(_heightAt(h, mu, 0.5 * (s0 + s1)), turb)
		for c in range(3):
			od[c] += ext[c] * (s1 - s0)
	return tuple(od)


def elevationSine(sun: float, reach: float = SUN_REACH) -> float:
	"""The sine of the elevation the sun is taken to stand at for a cloud layer: the sun's altitude in degrees plus its lift (see `SUN_REACH`)."""
	return math.sin(math.radians(sun + reach))


def transmittance(alt: float, sunMu: float, turb: float = TURBIDITY, steps: int = SUN_STEPS):
	"""The share of the sun's light that reaches height `alt` km, per colour channel, for the sun at `sunMu` (the sine of its elevation as seen from there):
	``exp(-optical depth)``, and zero behind the Earth's limb, which for a point at `alt` lies `degrees(acos(R / (R + alt)))` below its horizon, with a soft edge."""
	h = min(max(alt, 0.0), AIR_TOP - 0.01)
	limb = _limb(h)
	visible = _smooth(limb - LIMB_SOFT, limb + LIMB_SOFT, sunMu)
	if visible <= 0.0:
		return (0.0, 0.0, 0.0)
	od = opticalDepth(h, max(sunMu, limb + 1e-4), turb, steps)
	return tuple(math.exp(-x) * visible for x in od)


def sunlight(sun: float, alt: float = 4.0, turb: float = TURBIDITY, reach: float = SUN_REACH):
	"""The sun's colour on a cloud layer at `alt` km with the sun `sun` degrees above the horizon: linear RGB, 1.0 for a clear sky and the sun overhead
	at sea level, more for the thinner air higher up, then reddening as the sun sinks, and still there below the horizon (for a layer high enough to
	see it) until the limb hides it."""
	t = transmittance(alt, elevationSine(sun, reach), turb)
	return tuple(x / SUN_WHITE for x in t)


def _rayleighPhase(c: float) -> float:
	return 3.0 / (16.0 * math.pi) * (1.0 + c * c)


def _miePhase(c: float, g: float = MIE_G) -> float:
	return (1.0 - g * g) / (4.0 * math.pi * (1.0 + g * g - 2.0 * g * c) ** 1.5)


def _column(alt: float, sunMu: float, turb: float):
	"""Radiance scattered towards a viewer at `alt` looking straight up, for the sun at `sunMu`: ``(single, isotropic)``. The integral of Hillaire's
	eq. 1: along the column, view transmittance times the sun's transmittance at that height times the scattering coefficient times the phase function.
	The second value is the same with every phase function replaced by 1 / 4 pi, the seed of the multiple scattering."""
	# the angle between the zenith and the sun is 90 degrees minus the sun's elevation: its cosine is the sine of the elevation
	cosScat = sunMu
	phR, phM = _rayleighPhase(cosScat), _miePhase(cosScat)
	single, iso = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
	view = [1.0, 1.0, 1.0]
	prev = alt
	for i in range(COLUMN_STEPS):
		nxt = alt + (AIR_TOP - alt) * ((i + 1) / COLUMN_STEPS) ** 2
		h, ds = 0.5 * (prev + nxt), nxt - prev
		prev = nxt
		r, m, _ = densityShapes(h)
		ext = _extinction(h, turb)
		sun = transmittance(h, sunMu, turb, COLUMN_SUN_STEPS)
		for c in range(3):
			sr, sm = RAYLEIGH[c] * r, MIE_SCATTER * turb * m
			step = math.exp(-ext[c] * ds)
			w = view[c] * sun[c] * (1.0 - step) / max(ext[c], 1e-7)   # the exact integral of exp(-ext s) over the piece, times the sun's light
			single[c] += w * (sr * phR + sm * phM)
			iso[c] += w * (sr + sm) / (4.0 * math.pi)
			view[c] *= step
	return single, iso


def _skyRaw(alt: float, sunMu: float, turb: float):
	single, iso = _column(alt, sunMu, turb)
	k = MS_TRANSFER / (1.0 - MS_TRANSFER)
	return [s + k * i for s, i in zip(single, iso)]


def _skyShape(alt: float, sun: float, turb: float, reach: float):
	a = _skyRaw(alt, math.sin(math.radians(sun + reach)), turb)
	b = _skyRaw(alt, math.sin(math.radians(sun + reach + SKY_LIFT)), turb)
	return [(1.0 - SKY_LIFT_SHARE) * x + SKY_LIFT_SHARE * y for x, y in zip(a, b)]


def skylight(sun: float, alt: float = LAYER_ALT, turb: float = TURBIDITY, reach: float = SUN_REACH):
	"""The dome's light on a layer at `alt` km with the sun `sun` degrees up: linear RGB, about the shader's old `ambTop` (0.52, 0.64, 0.88) in clear daylight at 3 km,
	bluer as the sun sets, and falling away through twilight to nothing when the sun is some 12 degrees down. It excludes the night glow (moon, stars, towns)."""
	raw = _skyShape(alt, sun, turb, reach)
	luma = 0.2126 * raw[0] + 0.7152 * raw[1] + 0.0722 * raw[2]
	return tuple(SKY_GAIN * (x + (luma - x) * SKY_WHITENING) for x in raw)


#: The shader has no spare uniform, so the setting rides on the wind's direction (data2.z), an angle that only ever goes through cos and sin: a whole number of these
#: turns (a multiple of 8 pi, wider than the angle's own range of about -7.9 to 7.9) per tenth of the strength changes nothing for the wind. `clouds.frag` takes it off again.
WIND_PERIOD = 8.0 * math.pi


def packWind(angle: float, strength: float = 0.0) -> float:
	"""The shader's wind angle with `strength` (0..1, tenths) in it. Unchanged at 0."""
	tenths = round(max(0.0, min(1.0, float(strength or 0.0))) * 10)
	return angle + WIND_PERIOD * tenths if tenths else angle


def unpackWind(value: float) -> tuple[float, float]:
	"""`(angle, strength)` from what `packWind` made."""
	tenths = math.floor((value + 0.5 * WIND_PERIOD) / WIND_PERIOD)
	return value - WIND_PERIOD * tenths, tenths / 10.0
