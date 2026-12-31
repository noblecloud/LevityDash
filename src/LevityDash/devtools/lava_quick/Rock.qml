// A temperature as dry stone: a carved solid block. Lights the pictures `rock.py` traced once per number
// (`baked` comes from bakery look 'rock'). Same box as Lava.qml / Ice.qml / Stone.qml.
import QtQuick

ShaderEffect {
	id: rockItem
	property Item groundItem: null
	property point origin: Qt.point(x, y)   // where it is on `groundItem`, when that is not its own parent
	property bool background: false         // load the pictures off the GUI thread; `ready` says when they are there
	property string baked: "baked/rock"

	property vector4d sunDir: Qt.vector4d(-0.52, 0.62, 0.59, 0.95)
	property vector4d sunTint: Qt.vector4d(1.0, 0.95, 0.86, 0.95)
	property vector4d skyTint: Qt.vector4d(0.50, 0.62, 0.85, 0.55)
	property color darkColour: "#404145"
	property color lightColour: "#858078"
	property vector4d darkStone: Qt.vector4d(darkColour.r, darkColour.g, darkColour.b, 1)
	property vector4d lightStone: Qt.vector4d(lightColour.r, lightColour.g, lightColour.b, 1)

	property variant ground: ShaderEffectSource { sourceItem: rockItem.groundItem; sourceRect: Qt.rect(rockItem.origin.x, rockItem.origin.y, rockItem.width, rockItem.height); hideSource: false; live: true }
	property variant rock: Image { source: rockItem.baked === "" ? "" : rockItem.baked.indexOf("file:") === 0 ? rockItem.baked + "/rock.png" : Qt.resolvedUrl(rockItem.baked + "/rock.png"); smooth: true; asynchronous: rockItem.background; visible: false }
	readonly property bool ready: rock.status === Image.Ready

	layer.enabled: true
	blending: false
	fragmentShader: Qt.resolvedUrl("shaders/rock.frag.qsb")
}
