// The thermal playground's preview: a ground and the board's own ThermalValue.qml, driven from thermal_playground.py.
// Every property mirrors the row the Quick board sends a temperature label (canvas/quickthermal.py).
import QtQuick
import "../glass_quick"

Item {
	id: root
	property string ground: "grid"          // grid, night, day, card
	property var made: null                 // {look, folder, props, hang}, straight from Bakery
	property var rowState: null             // stone: the twelve target channels
	property var rowFrom: null              // stone: the state the glide starts from
	property real rowHot: 0                 // stone: how much lava shows through near the lava end
	property var rowLava: null              // stone: the lava pictures for that hand-over
	property int rowSeed: 1
	property real inner: 0                  // light the ice gives off itself
	property real floor: 1.7
	property real clock: 0                  // seconds; thermal_playground.py runs the frame timer
	property bool shown: false              // a number is up on screen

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
			visible: root.ground === "day"
			gradient: Gradient { GradientStop { position: 0; color: "#4f9be6" } GradientStop { position: 0.7; color: "#bfe0f8" } GradientStop { position: 1; color: "#e9f3f6" } }
		}
		Rectangle { anchors.fill: parent; visible: root.ground === "card"; color: "#0d0e11" }
		Rectangle {
			anchors.centerIn: parent
			visible: root.ground === "card"
			width: Math.round(root.width * 0.86)
			height: Math.round(root.height * 0.86)
			radius: Math.round(Math.min(root.width, root.height) * 0.06)
			color: "#23262d"
			border.color: "#3b4049"
			border.width: 2
		}
		Rectangle {
			id: grid
			anchors.fill: parent
			visible: root.ground === "grid"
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
	}
	ThermalValue {
		id: number
		objectName: "number"
		x: root.boxX; y: root.boxY; width: root.boxWidth; height: root.boxHeight
		origin: Qt.point(x, y)
		before: Qt.rect(0, 0, width, height)
		groundItem: scene
		clock: root.clock
		floor: root.floor; inner: root.inner
		made: root.made
		rowState: root.rowState; rowFrom: root.rowFrom; rowHot: root.rowHot; rowLava: root.rowLava; rowSeed: root.rowSeed
		onShown: there => root.shown = there
	}
}
