.pragma library
// How the wind blows and how far it has carried the snow and rain, for Precipitation.qml. devtools/make_snow_playground.py puts this same
// file in the playground page, so it uses nothing of Qt.
//
// `p` holds the settings: wind, variance, gustLength, pace, spread, roll, shutter (Precipitation.qml says what they are).

// Chance, -1..1, the same each time for the same `i`.
function chance(i, seed) {
	var x = Math.sin(i * 127.1 + seed * 311.7) * 43758.5453
	return 2 * (x - Math.floor(x)) - 1
}

// Drifts about in -1..1 as `t` goes on, smoothly and never the same way twice: a spline through one throw of the dice per unit of `t`.
function wander(t, seed) {
	var i = Math.floor(t), f = t - i, o = 1 - f
	var v = (chance(i, seed) * o * o * o + chance(i + 1, seed) * (3 * f * f * f - 6 * f * f + 4)
		+ chance(i + 2, seed) * (3 * o * o * o - 6 * o * o + 4) + chance(i + 3, seed) * f * f * f) / 6
	return Math.max(-1, Math.min(1, 1.5 * v))
}

function start() {
	return { t: 0, wind: 0, gale: 0, goingX: 0, goingY: 0, goneX: 0, goneY: 0, strewnX: 0, strewnY: 0, run: 0, swung: 0, swing: 1, shutter: 0, carried: 0 }
}

// `dt` seconds later. How far things have come is added up, so that a change of wind bends their way from here on and does not move
// what is already in the air.
function step(was, p, dt) {
	var t = was.t + dt
	// a long swell and shorter gusts on it; a strong wind varies by more than a breeze
	var n = 1.2 * wander(t / p.gustLength, 1) + 0.55 * wander(2.7 * t / p.gustLength, 2)
	var wind = p.wind + p.variance * n * (0.4 + 0.6 * Math.abs(p.wind))
	// gusts on top of a gale add less and less, up to 1.15
	var over = Math.abs(wind) - 0.85
	if (over > 0) wind = (wind < 0 ? -1 : 1) * (0.85 + 0.3 * (1 - Math.exp(-over / 0.3)))
	// Wind takes snow along far more than rain. A breeze only slants the fall; from about half of full wind it is driving snow, and at
	// full wind a blizzard, close to level and several times as fast.
	var goingX = 3.7 * wind * (1 + 6 * wind * wind)
	var goingY = p.pace * Math.max(0.25, 1 + 0.6 * p.variance * wander(1.6 * t / p.gustLength, 3))
	var speed = Math.sqrt(goingX * goingX + goingY * goingY)
	var g = Math.max(0, Math.min(1, (Math.abs(wind) - 0.35) / 0.45)), gale = g * g * (3 - 2 * g)
	var swing = p.roll * Math.pow(Math.max(1, speed / 6), 0.4)      // the faster the air goes by, the quicker they roll over
	return {
		t: t, wind: wind, gale: gale, goingX: goingX, goingY: goingY, swing: swing,
		shutter: p.shutter * gale,                                   // no motion blur in an ordinary fall
		goneX: was.goneX + goingX * dt, goneY: was.goneY + goingY * dt,
		strewnX: was.strewnX + p.spread * goingX * dt, strewnY: was.strewnY + p.spread * goingY * dt,
		run: was.run + speed * dt, swung: was.swung + swing * dt, carried: was.carried + wind * dt
	}
}

// Where it has got to at second `t` (stills and films).
function at(t, p) {
	var now = step(start(), p, 0)
	for (var left = t; left > 1e-6; left -= 1 / 60) now = step(now, p, Math.min(left, 1 / 60))
	return now
}
