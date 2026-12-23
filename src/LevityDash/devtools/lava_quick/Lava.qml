// A temperature as live lava: put it over `ground` (the item behind it). Its box is the baked field, 2.5 x 1.7 units, digits in the middle.
import QtQuick

ShaderEffect {
	id: lava
	property Item groundItem: null
	property string baked: "baked"
	property real clock: 0                  // seconds; whoever owns the frame rate drives it
	property real period: 4                 // seconds for one drip, start to start
	property real rest: 0                   // seconds a digit waits between drips
	property real lag: 0
	property real time: clock
	property real rise: (clock / 8) % 1
	property real shimmer: 0.045
	property real heat: 1
	property vector4d hang: Qt.vector4d(0.6979, 1.18, 1.2944, 1.1733)
	readonly property var one: motion(phase(0), 0.27, 0.0432)
	readonly property var two: motion(phase(0.46), 0.31, 0.0444)
	property vector4d dripA: Qt.vector4d(one.L, one.rb, one.neck, one.pinch)
	property vector4d dripB: Qt.vector4d(two.L, two.rb, two.neck, two.pinch)
	property vector4d drops: Qt.vector4d(one.fall, one.stretch, two.fall, two.stretch)
	property vector2d beads: Qt.vector2d(0.0441, 0.0453)
	property variant ground: ShaderEffectSource { sourceItem: lava.groundItem; sourceRect: Qt.rect(lava.x, lava.y, lava.width, lava.height); hideSource: false; live: true }
	property variant shape: Image { source: Qt.resolvedUrl(lava.baked + "/shape.png"); smooth: true; visible: false }
	property variant light: Image { source: Qt.resolvedUrl(lava.baked + "/light.png"); smooth: true; visible: false }
	property variant ripples: Image { source: Qt.resolvedUrl(lava.baked + "/noise.png"); smooth: true; visible: false }
	blending: false
	fragmentShader: Qt.resolvedUrl("shaders/lava.frag.qsb")

	function phase(offset) {
		var whole = period + rest, t = ((clock + lag) / whole + offset) % 1 * whole
		return t < period ? t / period : 0
	}
	function ease(a, b, x) { var t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t) }
	// A bead gathers, runs down ever faster, the neck gives way, the drop falls and what is left is pulled back up.
	function motion(p, far, big) {
		if (p < 0.64) {
			var s = Math.max(0, (p - 0.10) / 0.54), rb = big * (0.55 + 0.45 * ease(0, 0.42, p))
			return { L: -0.045 + 0.075 * ease(0, 0.30, p) + (far - 0.03) * Math.pow(s, 2.4), rb: rb, neck: rb * (0.80 - 0.52 * ease(0.15, 0.60, p)), pinch: ease(0.54, 0.64, p), fall: 0, stretch: 0 }
		}
		var u = (p - 0.64) / 0.36, back = Math.exp(-u * 7.5)
		return { L: -0.045 + (far * 0.60 + 0.045) * back * (1 + 0.10 * Math.sin(u * 20) * Math.exp(-u * 5)), rb: big * (0.55 - 0.12 * back), neck: big * (0.25 + 0.35 * (1 - back)), pinch: 0, fall: far + 0.10 * u + 1.55 * u * u, stretch: 1 + 0.55 * Math.exp(-u * 9) }
	}
}
