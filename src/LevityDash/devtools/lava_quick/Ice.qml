// A temperature as live ice: put it over `ground` (the item behind it). Same box as Lava.qml; `baked` comes from `bake.py --ice`.
import QtQuick

ShaderEffect {
	id: ice
	property Item groundItem: null
	property point origin: Qt.point(x, y)   // where it is on `groundItem`, when that is not its own parent
	property bool background: false         // load the pictures off the GUI thread; `ready` says when they are all there
	readonly property bool ready: [shape, light, rime, lines, strands, curve, broken].every(image => image.status === Image.Ready)
	property string baked: "baked/ice"
	property real frost: 0                // 0 clear .. 1 white all over
	property real ferns: 0                  // the feathery lines of the frost, 0..1
	property real cracks: 1                 // 0..1, how strongly the cracks and chips show
	property real pale: 1                   // 0 deep blue .. 1 light blue
	property real clear: 1                  // 0 cloudy .. 1 like glass: what is behind shows through, bent by the front, the back and the sides
	property real veins: 1                  // 0..1, white that grows in from the edges as fur and branching roots, for clear ice
	property real wet: 0                    // 0..1, a film of meltwater: sharp shine, less fur
	property real bevel: 0.068              // how wide the front edge rolls over into the sides, in field units: 0 sharp .. 0.14 round all the way across
	property real gloss: 1                  // how brightly the round edge shines, 0 dull .. 2
	property real shade: 0.35               // how dark the undersides are: ice that lets more light through has less
	property real inner: 0                  // 0..1, light the ice gives off itself, for a night sky (the Quick board sets it from how dark it is behind)
	property real rim: 0.9                  // 0..1, how white and solid the edges are
	property real powder: 0.5               // 0..1, dry white frost that has settled on it, mostly on what faces up and along the edges
	property real bend: 0.050
	property vector2d deep: Qt.vector2d(0, 0.058)      // how far, and which way on the screen, the back of the block lies: down shows its underside, up and to the right its top and right side
	property color edgeColour: "#e4f4ff"
	property real edge: 0.85
	property vector4d edgeLight: Qt.vector4d(edgeColour.r, edgeColour.g, edgeColour.b, edge)
	property variant ground: ShaderEffectSource { sourceItem: ice.groundItem; sourceRect: Qt.rect(ice.origin.x, ice.origin.y, ice.width, ice.height); hideSource: false; live: true }
	property variant shape: Image { source: Qt.resolvedUrl(ice.baked + "/shape.png"); smooth: true; asynchronous: ice.background; visible: false }
	property variant light: Image { source: Qt.resolvedUrl(ice.baked + "/light.png"); smooth: true; asynchronous: ice.background; visible: false }
	property variant rime: Image { source: Qt.resolvedUrl("baked/frost.png"); smooth: true; asynchronous: ice.background; visible: false }
	property variant lines: Image { source: Qt.resolvedUrl("baked/lines.png"); smooth: true; asynchronous: ice.background; visible: false }
	property variant strands: Image { source: Qt.resolvedUrl(ice.baked + "/veins.png"); smooth: true; asynchronous: ice.background; visible: false }
	property variant curve: Image { source: Qt.resolvedUrl(ice.baked + "/lens.png"); smooth: true; asynchronous: ice.background; visible: false }
	property variant broken: Image { source: Qt.resolvedUrl(ice.baked + "/breaks.png"); smooth: true; asynchronous: ice.background; visible: false }
	property real holds: 0                  // 1: there is something frozen into it, `held`, a picture of the same box with alpha
	property real reach: 1                  // below 1 it has not grown over all of that yet: `grown` says where it is (its lower half, green)
	property variant held: strands
	property variant grown: strands
	property bool still: true               // keep the finished picture and draw it again only when the ground, the number or a setting changes
	layer.enabled: still
	blending: false
	fragmentShader: Qt.resolvedUrl("shaders/ice.frag.qsb")
}
