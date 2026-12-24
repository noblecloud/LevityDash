// A temperature as live lava: put it over `ground` (the item behind it). Its box is the baked field, 2.5 x 1.7 units, digits in the middle.
import QtQuick

ShaderEffect {
	id: lava
	property Item groundItem: null
	property point origin: Qt.point(x, y)   // where it is on `groundItem`, when that is not its own parent
	property bool background: false         // load the pictures off the GUI thread; `ready` says when they are all there
	readonly property bool ready: [shape, light, ripples, boil].every(image => image.status === Image.Ready) && (rays <= 0 || streams.status === Image.Ready)
	property string baked: "baked"
	property real clock: 0                  // seconds; whoever owns the frame rate drives it
	property real period: 4                 // seconds for one drip, start to start
	property real rest: 7.1                 // seconds a digit waits between drips
	property real lag: 0
	property real time: clock % 3600       // every pattern in the shader repeats after an hour, so the numbers stay small on a board that runs for weeks
	property real churn: 2                  // how fast the skin boils, 0 = still; a whole number, or it jumps once an hour
	property real billow: 1.15              // how far the cells swell, in brightness and at the outline
	property real rise: (clock / 8) % 1
	property real shimmer: 0.045
	property real heat: 1
	property color edgeColour: "#ff932c"
	property real edge: 1                   // strength of the light round every silhouette, 0..1
	property vector4d edgeLight: Qt.vector4d(edgeColour.r, edgeColour.g, edgeColour.b, edge)
	property real relief: 0.6               // height of the bumps, 0 = smooth
	property real floor: 1.7                // where a falling drop has burnt out, in field units: the bottom edge of the card
	property vector4d hang: Qt.vector4d(0.6953, 1.1733, 1.2912, 1.1667)
	readonly property var one: motion(phase(0), Math.min(0.27, floor - roots.y - 0.15), 0.0432)
	readonly property var two: motion(phase(0.46), Math.min(0.31, floor - roots.w - 0.15), 0.0444)
	property vector4d dripA: drawn(one)
	property vector4d dripB: drawn(two)
	property vector4d drops: Qt.vector4d(one.fall, beads.x > 0.002 ? one.stretch : 0, two.fall, beads.y > 0.002 ? two.stretch : 0)
	property real melt: 0                   // 0..1 on the way to the number in `next`; the owner then moves `next` into `baked` and goes back to 0
	property string next: ""
	property vector4d nextHang: hang
	readonly property vector4d roots: melt < 0.5 ? hang : nextHang
	readonly property real hold: melt <= 0 || melt >= 1 ? 1 : 1 - ease(0, 0.22, melt) + ease(0.80, 1, melt)   // drips are drawn in while the number melts
	property vector2d beads: Qt.vector2d(0.0441 * hold * remains(roots.y + one.fall), 0.0453 * hold * remains(roots.w + two.fall))
	property variant ground: ShaderEffectSource { sourceItem: lava.groundItem; sourceRect: Qt.rect(lava.origin.x, lava.origin.y, lava.width, lava.height); hideSource: false; live: true }
	property variant shape: Image { source: Qt.resolvedUrl(lava.baked + "/shape.png"); smooth: true; asynchronous: lava.background; visible: false }
	property variant light: Image { source: Qt.resolvedUrl(lava.baked + "/light.png"); smooth: true; asynchronous: lava.background; visible: false }
	property variant ripples: Image { source: Qt.resolvedUrl("baked/noise.png"); smooth: true; asynchronous: lava.background; visible: false }
	property variant boil: Image { source: Qt.resolvedUrl("baked/boil.png"); smooth: true; asynchronous: lava.background; visible: false }
	property real rays: 0.63                // 0..1, how bright the streamers of light are that stand off the outline, like the sun's corona
	property real rayContrast: 4.25         // 0.5 one soft glow .. 5 separate rays with dark between them
	property real rayLength: 0.2            // 0.05 .. 3
	property real rayFine: 0.83             // 0 broad .. 1 thin
	property variant streams: Image { source: lava.rays > 0 ? Qt.resolvedUrl(lava.baked + "/rays.png") : ""; smooth: true; asynchronous: lava.background; visible: false }
	property variant nextShape: Image { source: lava.next ? Qt.resolvedUrl(lava.next + "/shape.png") : ""; smooth: true; asynchronous: lava.background; visible: false }
	property variant nextLight: Image { source: lava.next ? Qt.resolvedUrl(lava.next + "/light.png") : ""; smooth: true; asynchronous: lava.background; visible: false }
	blending: false
	fragmentShader: Qt.resolvedUrl("shaders/lava.frag.qsb")

	readonly property bool lively: [phase(0), phase(0.46)].some(p => p > 0.5)   // a drop is about to fall, falls, or the rest springs back: worth more frames than the slow boil

	function phase(offset) {
		var whole = period + rest, t = ((clock + lag) / whole + offset) % 1 * whole
		return t < period ? t / period : 0
	}
	function drawn(m) { return Qt.vector4d(-0.075 + (m.L + 0.075) * hold, m.rb * (0.05 + 0.95 * hold), m.neck * (0.05 + 0.95 * hold), m.pinch) }
	function remains(y) { return 1 - ease(floor - 0.14, floor - 0.02, y) }   // share of the drop still glowing at height y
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
