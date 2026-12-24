import QtQuick

Item {
	id: root
	property int count: 1
	property bool lava: true
	property bool ice: false                // ice instead of lava
	property string iceBaked: "baked/ice"
	property var iceValues: []              // folders, one per number, instead of iceBaked for all
	property real frost: 0
	property real pale: 1
	property real clear: 1
	property real ferns: 0
	property real cracks: 1
	property real veins: 1
	property real powder: 0.5
	property real rim: 0.9
	property real wet: 0
	property real bevel: 0.068
	property real gloss: 1
	property real shade: 0.35
	property real inner: 0
	property bool card: true                // the card and the graph lines behind each number
	property url behind: ""                 // a picture for the background
	property vector2d deep: Qt.vector2d(0, 0.058)   // of the ice, see Ice.qml
	property real shimmer: 0.045
	property real clock: 0
	property real rays: 0.63
	property real rayContrast: 4.25
	property real rayLength: 0.2
	property real rayFine: 0.83
	property int fps: 0                     // 0 = every screen refresh, else a timer
	property bool running: false
	FrameAnimation { running: root.running && root.fps === 0; onTriggered: root.clock += Math.min(frameTime, 0.1) }
	Timer { interval: 1000 / Math.max(1, root.fps); running: root.running && root.fps > 0; repeat: true; onTriggered: root.clock += interval / 1000 }
	property real rest: 7.1
	property real edge: 1
	property color edgeColour: "#ff932c"
	property var values: [{ baked: "baked", hang: [[0.6953, 1.1733], [1.2912, 1.1667]] }]   // one per number, repeated to fill `count`
	property real span: 0.62                // width of one value, as a share of the window
	Item {
		id: scene
		anchors.fill: parent
		Rectangle { anchors.fill: parent; gradient: Gradient { GradientStop { position: 0; color: "#1b1c2b" } GradientStop { position: 1; color: "#28324a" } } }
		Image { anchors.fill: parent; source: root.behind; fillMode: Image.PreserveAspectCrop }
		Repeater {
			model: root.card ? root.count : 0
			Item {
				readonly property int across: root.count > 1 ? 2 : 1
				readonly property real cell: root.width / across
				readonly property real cellY: root.height / Math.ceil(root.count / across)
				width: cell * 0.88; height: Math.min(cellY * 0.84, width * 0.62)
				x: Math.round((index % across + 0.5) * cell - width / 2); y: Math.round((Math.floor(index / across) + 0.5) * cellY - height / 2)
				Rectangle { anchors.fill: parent; radius: height * 0.04; color: root.behind == "" ? "#3a3a46" : "#283a3a46"; border.color: "#4c4c58" }
				Canvas {   // a small graph behind the number, for the hot air to bend
					anchors.fill: parent
					onPaint: { var c = getContext("2d"); c.reset(); c.strokeStyle = "#c9a98a"; c.lineWidth = Math.max(1.5, height * 0.006); c.beginPath(); for (var i = 0; i <= 200; i++) { var u = i / 200; c.lineTo(u * width, height * (0.16 - 0.10 * Math.sin(u * 5.4 - 0.6) - 0.02 * Math.sin(u * 17))) } c.stroke(); c.strokeStyle = "#55535e"; c.lineWidth = 1; for (var k = 1; k < 5; k++) { c.beginPath(); c.moveTo(0, height * k / 5); c.lineTo(width, height * k / 5); c.stroke() } }
				}
			}
		}
	}
	Repeater {
		model: root.lava && !root.ice ? root.count : 0
		Lava {
			readonly property int across: root.count > 1 ? 2 : 1
			readonly property real cell: root.width / across
			readonly property real cellY: root.height / Math.ceil(root.count / across)
			width: Math.round(Math.min(cell, cellY * 2.5 / 1.7)); height: Math.round(width * 1.7 / 2.5)   // whole pixels, or a kept picture sits one off
			x: Math.round((index % across + 0.5) * cell - width / 2); y: Math.round((Math.floor(index / across) + 0.5) * cellY - height / 2)
			floor: (0.5 + Math.min(cellY * 0.84, cell * 0.88 * 0.62) / 2 / height) * 1.7
			readonly property var value: root.values[index % root.values.length]
			readonly property var none: [-9, 0]
			baked: value.baked; hang: Qt.vector4d(...(value.hang[0] ?? none), ...(value.hang[1] ?? none))
			groundItem: scene; clock: root.clock; lag: index * 1.37; rest: root.rest; edge: root.edge; edgeColour: root.edgeColour; shimmer: root.shimmer; rays: root.rays; rayContrast: root.rayContrast; rayLength: root.rayLength; rayFine: root.rayFine
		}
	}
	Repeater {
		model: root.lava && root.ice ? root.count : 0
		Ice {
			readonly property int across: root.count > 1 ? 2 : 1
			readonly property real cell: root.width / across
			readonly property real cellY: root.height / Math.ceil(root.count / across)
			width: Math.round(Math.min(cell, cellY * 2.5 / 1.7)); height: Math.round(width * 1.7 / 2.5)   // whole pixels, or a kept picture sits one off
			x: Math.round((index % across + 0.5) * cell - width / 2); y: Math.round((Math.floor(index / across) + 0.5) * cellY - height / 2)
			groundItem: scene; baked: root.iceValues.length ? root.iceValues[index % root.iceValues.length] : root.iceBaked; frost: root.frost; pale: root.pale; clear: root.clear; ferns: root.ferns; cracks: root.cracks; veins: root.veins; powder: root.powder; rim: root.rim; wet: root.wet; bevel: root.bevel; gloss: root.gloss; shade: root.shade; inner: root.inner; deep: root.deep
		}
	}
}
