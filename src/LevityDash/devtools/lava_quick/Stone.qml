// A temperature as stone: one material walking from molten seams through basalt, damp, beads, frost and ice skin to
// clear ice. Same box as Lava.qml / Ice.qml; `baked` comes from bakery look 'stone' (`bake.stonepictures`).
import QtQuick

ShaderEffect {
	id: stoneItem
	property Item groundItem: null
	property point origin: Qt.point(x, y)   // where it is on `groundItem`, when that is not its own parent
	property bool background: false         // load the pictures off the GUI thread; `ready` says when they are all there
	property string baked: "baked/stone"
	property string next: ""                // folder of the number it is crumbling into
	property bool still: true               // keep the finished picture; draw again only when something changes
	property int seed: 1

	// State targets (12 channels) and the optional state to start a glide from. Smoothed here, critically damped.
	property var targetState: null
	property var fromState: null
	property vector4d sm0: Qt.vector4d(0, 1, 1, 0)    // molten, crust, matte, damp
	property vector4d sm1: Qt.vector4d(0, 0, 0, 0)    // beads, drip, rime, crackWiden
	property vector4d sm2: Qt.vector4d(0, 1, 1, 0)    // skin, core, clarity, thaw
	property vector4d vel0: Qt.vector4d(0, 0, 0, 0)
	property vector4d vel1: Qt.vector4d(0, 0, 0, 0)
	property vector4d vel2: Qt.vector4d(0, 0, 0, 0)
	property vector4d goal0: Qt.vector4d(0, 1, 1, 0)
	property vector4d goal1: Qt.vector4d(0, 0, 0, 0)
	property vector4d goal2: Qt.vector4d(0, 1, 1, 0)
	property bool gliding: false
	property bool started: false
	property real lastClock: 0

	readonly property real molten: sm0.x
	readonly property real crust: sm0.y
	readonly property real matte: sm0.z
	readonly property real damp: sm0.w
	readonly property real beads: sm1.x
	readonly property real drip: sm1.y
	readonly property real rime: sm1.z
	readonly property real crackWiden: sm1.w
	readonly property real skin: sm2.x
	readonly property real core: sm2.y
	readonly property real clarity: sm2.z
	readonly property real thaw: sm2.w

	// Live constants.
	property real clock: 0           // seconds; whoever owns the frame rate drives it
	property real shimmer: 0.045
	property real relief: 0.5
	property real beadScale: 3.0
	property real reach: 1.0
	property real moss: 0
	property real stoneScale: 1.6
	property color edgeColour: "#e4f4ff"
	property real edge: 0.85
	property vector4d edgeLight: Qt.vector4d(edgeColour.r, edgeColour.g, edgeColour.b, edge)
	property color seamColour: "#ff932c"
	property real frost: 0
	property real ferns: 0
	property real cracks: 1
	property real pale: 1
	property real clear: 1
	property real veins: 1
	property real wet: 0
	property real bevel: 0.068
	property real gloss: 1
	property real inner: 0
	property real shade: 0.35
	property real rim: 0.9
	property real powder: 0.5
	property real bend: 0.050
	property vector2d deep: Qt.vector2d(0, 0.058)
	property vector4d sunDir: Qt.vector4d(-0.42, 0.62, 0.66, 0.9)
	property vector4d sunTint: Qt.vector4d(1.0, 0.97, 0.92, 0.85)
	property vector4d skyTint: Qt.vector4d(0.55, 0.66, 0.88, 0.45)
	property color darkColour: "#25272b"
	property color lightColour: "#4b4e54"
	property vector4d darkStone: Qt.vector4d(darkColour.r, darkColour.g, darkColour.b, 1)
	property vector4d lightStone: Qt.vector4d(lightColour.r, lightColour.g, lightColour.b, 1)
	property real swap: 0            // 0..1 crumble dissolve to `next`
	property vector4d runner: Qt.vector4d(-9, -9, 0, 0)
	property vector4d trail: Qt.vector4d(-9, 0, 0, 0)
	property vector4d inkBox: Qt.vector4d(0.4, 2.1, 0.45, 1.15)

	property variant ground: ShaderEffectSource { sourceItem: stoneItem.groundItem; sourceRect: Qt.rect(stoneItem.origin.x, stoneItem.origin.y, stoneItem.width, stoneItem.height); hideSource: false; live: true }
	property variant shape: Image { source: Qt.resolvedUrl(stoneItem.baked + "/iceshape.png"); smooth: true; asynchronous: stoneItem.background; visible: false }
	property variant light: Image { source: Qt.resolvedUrl(stoneItem.baked + "/icelight.png"); smooth: true; asynchronous: stoneItem.background; visible: false }
	property variant frostTile: Image { source: Qt.resolvedUrl("baked/frost.png"); smooth: true; asynchronous: stoneItem.background; visible: false }
	property variant lines: Image { source: Qt.resolvedUrl("baked/lines.png"); smooth: true; asynchronous: stoneItem.background; visible: false }
	property variant strands: Image { source: Qt.resolvedUrl(stoneItem.baked + "/veins.png"); smooth: true; asynchronous: stoneItem.background; visible: false }
	property variant curve: Image { source: Qt.resolvedUrl(stoneItem.baked + "/lens.png"); smooth: true; asynchronous: stoneItem.background; visible: false }
	property variant broken: Image { source: Qt.resolvedUrl(stoneItem.baked + "/breaks.png"); smooth: true; asynchronous: stoneItem.background; visible: false }
	property variant stoneShape: Image { source: Qt.resolvedUrl(stoneItem.baked + "/shape.png"); smooth: true; asynchronous: stoneItem.background; visible: false }
	property variant stoneLight: Image { source: Qt.resolvedUrl(stoneItem.baked + "/light.png"); smooth: true; asynchronous: stoneItem.background; visible: false }
	property variant stoneseams: Image { source: Qt.resolvedUrl(stoneItem.baked + "/stoneseams.png"); smooth: true; asynchronous: stoneItem.background; visible: false }
	property variant stone: Image { source: Qt.resolvedUrl("baked/stone.png"); smooth: true; asynchronous: stoneItem.background; visible: false }
	property variant beadTile: Image { source: Qt.resolvedUrl("baked/beads.png"); smooth: true; asynchronous: stoneItem.background; visible: false }
	property variant noise: Image { source: Qt.resolvedUrl("baked/noise.png"); smooth: true; asynchronous: stoneItem.background; visible: false }
	property variant nextShape: Image { source: stoneItem.next ? Qt.resolvedUrl(stoneItem.next + "/shape.png") : ""; smooth: true; asynchronous: stoneItem.background; visible: false }
	property variant nextLight: Image { source: stoneItem.next ? Qt.resolvedUrl(stoneItem.next + "/light.png") : ""; smooth: true; asynchronous: stoneItem.background; visible: false }
	property variant nextSeams: Image { source: stoneItem.next ? Qt.resolvedUrl(stoneItem.next + "/stoneseams.png") : ""; smooth: true; asynchronous: stoneItem.background; visible: false }
	readonly property var dbg: [shape.status, light.status, frostTile.status, lines.status, strands.status, curve.status, broken.status, stoneShape.status, stoneLight.status, stoneseams.status, stoneItem.status, beadTile.status, noise.status]
	readonly property bool ready: [shape, light, frostTile, lines, strands, curve, broken, stoneShape, stoneLight, stoneseams, stone, beadTile, noise].every(image => image.status === Image.Ready)
		&& (next === "" || [nextShape, nextLight, nextSeams].every(image => image.status === Image.Ready))
	layer.enabled: still
	blending: false
	fragmentShader: Qt.resolvedUrl("shaders/stone.frag.qsb")

	// A first reading glides in from comfortable stone (or from `fromState`); later ones glide from where they are.
	function applyTarget(a, from) {
		if (!a || a.length < 12) return
		if (!started) {
			started = true
			if (from && from.length >= 12) {
				sm0 = Qt.vector4d(from[0], from[1], from[2], from[3])
				sm1 = Qt.vector4d(from[4], from[5], from[6], from[7])
				sm2 = Qt.vector4d(from[8], from[9], from[10], from[11])
			}
			vel0 = vel1 = vel2 = Qt.vector4d(0, 0, 0, 0)
		}
		goal0 = Qt.vector4d(a[0], a[1], a[2], a[3])
		goal1 = Qt.vector4d(a[4], a[5], a[6], a[7])
		goal2 = Qt.vector4d(a[8], a[9], a[10], a[11])
		gliding = true
		lastClock = clock
	}
	onTargetStateChanged: applyTarget(targetState, fromState)
	Component.onCompleted: if (targetState) applyTarget(targetState, fromState)

	function stepOne(x, v, t, dt, omega) {
		var a = omega * omega * (t - x) - 2 * omega * v
		v += a * dt
		x += v * dt
		return [x, v]
	}
	function spring(v, g, vv, dt) {
		var r0 = stepOne(v.x, vv.x, g.x, dt, 5.2), r1 = stepOne(v.y, vv.y, g.y, dt, 5.2)
		var r2 = stepOne(v.z, vv.z, g.z, dt, 5.2), r3 = stepOne(v.w, vv.w, g.w, dt, 5.2)
		return [Qt.vector4d(r0[0], r1[0], r2[0], r3[0]), Qt.vector4d(r0[1], r1[1], r2[1], r3[1])]
	}
	function near(v, g) {
		return Math.abs(v.x - g.x) < 0.002 && Math.abs(v.y - g.y) < 0.002 && Math.abs(v.z - g.z) < 0.002 && Math.abs(v.w - g.w) < 0.002
	}
	function advance(dt) {
		if (gliding) {
			var a = spring(sm0, goal0, vel0, dt); sm0 = a[0]; vel0 = a[1]
			var b = spring(sm1, goal1, vel1, dt); sm1 = b[0]; vel1 = b[1]
			var c = spring(sm2, goal2, vel2, dt); sm2 = c[0]; vel2 = c[1]
			if (near(sm0, goal0) && near(sm1, goal1) && near(sm2, goal2)) {
				sm0 = goal0; sm1 = goal1; sm2 = goal2
				vel0 = vel1 = vel2 = Qt.vector4d(0, 0, 0, 0)
				gliding = false
			}
		}
		updateMotion()
	}
	onClockChanged: {
		var dt = clock - lastClock
		lastClock = clock
		if (dt < 0 || dt > 0.2) dt = 0.033
		if (dt > 0) advance(dt)
	}

	// Runners: one bead per digit now and then, seeded per digit so the digits are out of step; never more than one at a time.
	function hash(n) { var x = Math.sin(n * 12.9898 + 78.233) * 43758.5453; return x - Math.floor(x) }
	property int runnerDigit: -1
	function updateMotion() {
		var on = drip > 0.05 && core > 0.3 && !gliding
		var two = (inkBox.y - inkBox.x) > 1.15
		var best = null
		if (on) {
			var span = inkBox.y - inkBox.x, top = inkBox.z, bot = inkBox.w
			for (var d = 0; d < (two ? 2 : 1); d++) {
				var period = 20 + 25 * hash(seed * 0.37 + d * 1.7)
				var offset = 8 + 6 * hash(seed * 0.71 + d * 3.1)
				var t = ((clock + offset) % (period + 2.5))
				var x = inkBox.x + span * (two ? (d === 0 ? 0.30 : 0.70) : 0.5)
				if (t < 2.5) {
					var u = t / 2.5
					var run = 0.75 * u
					var y = top + (bot - top) * run
					var rad = 0.026 + 0.012 * Math.sin(Math.PI * Math.min(1, u * 1.15))
					var alpha = Math.sin(Math.PI * Math.min(1, u * 1.05)) * (0.55 + 0.45 * drip)
					// swell -> run -> stretch, the family of Lava.qml's motion
					best = {d: d, x: x, y: y, r: rad * (1.0 + 0.25 * Math.max(0, u - 0.75) * 4), a: alpha,
						trailA: alpha * 0.85, trailTop: Math.max(top, y - 0.15)}
				} else if (t < 27.5) {
					var dry = 1 - (t - 2.5) / 25
					var yEnd = top + (bot - top) * 0.75
					if (!best) best = {d: d, x: x, y: -9, r: 0, a: 0, trailA: 0.85 * dry * (0.55 + 0.45 * drip), trailTop: yEnd - 0.15, trailEnd: yEnd}
				}
			}
		}
		if (best && best.a > 0.001) {
			runner = Qt.vector4d(best.x, best.y, best.r, best.a)
			trail = Qt.vector4d(best.x, best.trailTop, best.y > 0 ? best.y : (best.trailEnd || best.y), best.trailA)
		} else if (best && best.trailA > 0.001) {
			runner = Qt.vector4d(-9, -9, 0, 0)
			trail = Qt.vector4d(best.x, best.trailTop, best.trailEnd || best.trailTop + 0.15, best.trailA)
		} else {
			runner = Qt.vector4d(-9, -9, 0, 0)
			trail = Qt.vector4d(-9, 0, 0, 0)
		}
	}
}
