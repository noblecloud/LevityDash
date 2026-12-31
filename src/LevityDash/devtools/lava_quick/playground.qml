// The playground's preview: a ground, and one ice, lava or stone number over it. playground.py sets every property.
import QtQuick

Item {
	id: root
	property string mode: "ice"             // which number is shown
	property string iceBaked: ""
	property string lavaBaked: ""
	property string stoneBaked: ""
	property bool iceReady: false
	property bool lavaReady: false
	property bool stoneReady: false
	property var stoneState: null
	property var stoneFrom: null
	property real stoneClock: 0
	property real stoneSwap: 0
	property string stoneNext: ""
	property string ground: "night"         // night, sunset, day, grid, colour or picture
	property color plain: "#6d7f8f"
	property url picture: ""
	property bool graph: false
	property bool playing: true

	readonly property real boxWidth: Math.min(width, height * 0.93 * 2.5 / 1.7)
	readonly property real boxHeight: boxWidth * 1.7 / 2.5
	readonly property real boxX: Math.round((width - boxWidth) / 2)
	readonly property real boxY: Math.round((height - boxHeight) / 2 + boxHeight * 0.045)

	Item {
		id: scene
		anchors.fill: parent
		Rectangle {
			anchors.fill: parent
			visible: root.ground === "night"
			gradient: Gradient { GradientStop { position: 0; color: "#1b1c2b" } GradientStop { position: 1; color: "#28324a" } }
		}
		Rectangle {
			anchors.fill: parent
			visible: root.ground === "sunset"
			gradient: Gradient {
				GradientStop { position: 0; color: "#2d2a5a" }
				GradientStop { position: 0.45; color: "#a4466f" }
				GradientStop { position: 0.72; color: "#f08a4b" }
				GradientStop { position: 1; color: "#3a2230" }
			}
		}
		Rectangle {
			anchors.fill: parent
			visible: root.ground === "day"
			gradient: Gradient { GradientStop { position: 0; color: "#4f9be6" } GradientStop { position: 0.7; color: "#bfe0f8" } GradientStop { position: 1; color: "#e9f3f6" } }
		}
		Rectangle { anchors.fill: parent; visible: root.ground === "colour"; color: root.plain }
		Rectangle {
			id: grid
			anchors.fill: parent
			visible: root.ground === "grid" || root.ground === "picture"
			color: "black"
			readonly property real step: Math.max(16, Math.round(height / 18))
			Repeater {
				model: root.ground === "grid" ? Math.ceil(grid.width / grid.step) : 0
				Rectangle { x: Math.round(grid.width / 2 % grid.step + index * grid.step); width: 2; height: grid.height; color: "white" }
			}
			Repeater {
				model: root.ground === "grid" ? Math.ceil(grid.height / grid.step) : 0
				Rectangle { y: Math.round(grid.height / 2 % grid.step + index * grid.step); height: 2; width: grid.width; color: "white" }
			}
		}
		Image { anchors.fill: parent; visible: root.ground === "picture"; source: root.picture; fillMode: Image.PreserveAspectCrop }
		Canvas {   // a few graph lines behind the number
			x: root.boxX + root.boxWidth * 0.04; y: root.boxY + root.boxHeight * 0.1
			width: root.boxWidth * 0.92; height: root.boxHeight * 0.8
			visible: root.graph
			onWidthChanged: requestPaint()
			onHeightChanged: requestPaint()
			onVisibleChanged: requestPaint()
			onPaint: {
				var c = getContext("2d"); c.reset()
				c.strokeStyle = "#55535e"; c.lineWidth = 1
				for (var k = 1; k < 5; k++) { c.beginPath(); c.moveTo(0, height * k / 5); c.lineTo(width, height * k / 5); c.stroke() }
				c.strokeStyle = "#c9a98a"; c.lineWidth = Math.max(1.5, height * 0.008); c.beginPath()
				for (var i = 0; i <= 200; i++) { var u = i / 200; c.lineTo(u * width, height * (0.48 - 0.24 * Math.sin(u * 5.4 - 0.6) - 0.05 * Math.sin(u * 17))) }
				c.stroke()
			}
		}
	}
	Ice {
		objectName: "ice"
		x: root.boxX; y: root.boxY; width: root.boxWidth; height: root.boxHeight
		groundItem: scene
		baked: root.iceBaked
		visible: root.mode === "ice" && root.iceReady
	}
	Lava {
		id: lava
		objectName: "lava"
		x: root.boxX; y: root.boxY; width: root.boxWidth; height: root.boxHeight
		groundItem: scene
		baked: root.lavaBaked
		visible: root.mode === "lava" && root.lavaReady
	}
	Stone {
		id: stone
		objectName: "stone"
		x: root.boxX; y: root.boxY; width: root.boxWidth; height: root.boxHeight
		groundItem: scene
		baked: root.stoneBaked
		next: root.stoneNext
		swap: root.stoneSwap
		targetState: root.stoneState
		fromState: root.stoneFrom
		clock: root.stoneClock
		visible: root.mode === "stone" && root.stoneReady
		onReadyChanged: root.stoneReady = ready
		Component.onCompleted: root.stoneReady = ready
	}
	FrameAnimation { running: root.playing && lava.visible; onTriggered: lava.clock += Math.min(frameTime, 0.1) }
	FrameAnimation { running: root.playing && stone.visible; onTriggered: stone.clock += Math.min(frameTime, 0.1) }
}
