// A temperature as one block of stone, from the last glow in its cracks to pieces frozen into ice. Lights the pictures `rock.py`
// traced once per number (`baked` comes from bakery look 'rock'). Same box as Lava.qml and Ice.qml.
import QtQuick

Item {
	id: block
	property Item groundItem: null
	property point origin: Qt.point(x, y)   // where it is on `groundItem`, when that is not its own parent
	property bool background: false         // load the pictures off the GUI thread; `ready` says when they are there
	property string baked: "baked/rock"
	property var props: ({})                // from the bakery: hot, wet, flow, frozen (`rock.weathering`), and Ice.qml's below freezing
	property real rising: 0.5               // 0 it is getting colder, 1 warmer: how the glow looks
	property real clock: 0                  // seconds
	property real inner: 0                  // light the ice gives off itself
	property real hot: props.hot || 0
	property real flow: props.flow || 0
	readonly property bool frozen: (props.ice || 0) > 0
	readonly property bool lively: hot > 0.03 || (flow > 0.05 && !frozen)
	readonly property real tick: lively ? clock % 3600 : 0
	readonly property bool ready: rockPicture.status === Image.Ready && seamsPicture.status === Image.Ready && (!frozen || (ice.item !== null && ice.item.ready))

	property vector4d sunDir: Qt.vector4d(-0.52, 0.62, 0.59, 0.95)
	property vector4d sunTint: Qt.vector4d(1.0, 0.95, 0.86, 0.95)
	property vector4d skyTint: Qt.vector4d(0.50, 0.62, 0.85, 0.55)
	property color darkColour: "#8a8b90"
	property color lightColour: "#e2dcd2"

	function at(name) { return baked === "" ? "" : baked.indexOf("file:") === 0 ? baked + name : Qt.resolvedUrl(baked + name) }
	Image { id: rockPicture; source: block.at("/rock.png"); smooth: true; asynchronous: block.background; visible: false }
	Image { id: seamsPicture; source: block.at("/seams.png"); smooth: true; asynchronous: block.background; visible: false }

	component Stone: ShaderEffect {
		width: block.width
		height: block.height
		property real hot: block.hot
		property real rising: block.rising
		property real flow: block.flow
		property real time: block.tick
		property real alone: 0
		property vector4d sunDir: Qt.vector4d(block.sunDir.x, block.sunDir.y, block.sunDir.z, block.sunDir.w * (1 - 0.75 * block.inner))    // less light when it is dark behind
		property vector4d sunTint: block.sunTint
		property vector4d skyTint: block.skyTint
		property vector4d darkStone: Qt.vector4d(block.darkColour.r, block.darkColour.g, block.darkColour.b, 1)
		property vector4d lightStone: Qt.vector4d(block.lightColour.r, block.lightColour.g, block.lightColour.b, 1)
		property variant ground: ShaderEffectSource { sourceItem: block.groundItem; sourceRect: Qt.rect(block.origin.x, block.origin.y, block.width, block.height); hideSource: false; live: true }
		property variant rock: rockPicture
		property variant seams: seamsPicture
		fragmentShader: Qt.resolvedUrl("shaders/rock.frag.qsb")
	}
	Stone { blending: false; layer.enabled: true; visible: !block.frozen || (block.props.ice || 0) < 0.97 }
	Loader {                                // below freezing the ice grows over it, with the pieces inside
		id: ice
		active: block.frozen
		anchors.fill: parent
		sourceComponent: Component {
			Ice {
				groundItem: block.groundItem; origin: block.origin; background: block.background
				baked: block.baked; inner: block.inner
				powder: block.props.powder; rim: block.props.rim; wet: block.props.wetIce; bevel: block.props.bevel
				holds: 1; reach: block.props.ice
				held: ShaderEffectSource { sourceItem: Stone { alone: 1; visible: false; parent: block } hideSource: true; live: true }
				grown: seamsPicture
				blending: true
			}
		}
	}
}
