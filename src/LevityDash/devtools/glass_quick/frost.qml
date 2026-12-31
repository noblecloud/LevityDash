// Frost look sheet (devtools/glass_quick_frost.py): cards at different `ice`, over one sky picture, each with a label as a card has.
import QtQuick

Item {
	id: root
	property string skySource: ""
	property var amounts: [0.25, 0.5, 0.75, 1.0]
	property real cardW: 330
	property real cardH: 420
	property real cardR: 48
	property real scale_: 1.0
	property real rain: 0.0
	property real seed: 3
	property color skyColor: "#ffffff"
	property real iceSun: 0.0
	property real dew: 0.0
	property real dewFreeze: 0.0
	property real dewSun: 0.0
	property var labels: []           // big text per card (a time, a temperature); empty keeps the temperatures below
	property var notes: []            // small text under it ("Feels like" by default)
	property string title: ""         // the line at the top; empty lists the ice amounts
	property bool everyFrame: false   // a speck that never stops, so a still scene draws frames too

	Image { id: sky; anchors.fill: parent; source: root.skySource; fillMode: Image.Stretch }
	Repeater {
		model: root.amounts.length
		GlassEffect {
			x: 30 + index * (root.cardW + 24); y: 80
			width: root.cardW; height: root.cardH
			radius: root.cardR
			backdropItem: sky
			style: "liquid"
			blur: 0.012; depth: 0.14; dispersion: 0.3; haze: 0.2
			tint: "#0a1221"; tintAmount: 0.10
			color: root.skyColor
			ice: root.amounts[index]
			iceSeed: root.seed + index
			iceScale: root.scale_
			iceSun: root.iceSun
			dew: root.dew
			dewFreeze: root.dewFreeze
			dewSun: root.dewSun
			dewSeed: root.seed + index
			dewScale: root.scale_
			rain: root.rain
			rainFreeze: 4.0
			Column {
				anchors.centerIn: parent
				Text { anchors.horizontalCenter: parent.horizontalCenter; color: "white"; font.pixelSize: parent.parent.height * 0.26; text: root.labels.length > index ? root.labels[index] : [-2, -6, -12, -18][index % 4] + "°" }
				Text { anchors.horizontalCenter: parent.horizontalCenter; color: "#e0ffffff"; font.pixelSize: parent.parent.height * 0.08; text: root.notes.length > index ? root.notes[index] : "Feels like" }
			}
		}
	}
	Rectangle {
		visible: root.everyFrame; width: 2; height: 2; color: "#40808080"
		NumberAnimation on x { running: root.everyFrame; from: 0; to: 20; duration: 700; loops: Animation.Infinite }
	}
	Text { x: 30; y: 20; color: "white"; font.pixelSize: 26; text: root.title !== "" ? root.title : "ice  " + root.amounts.join("  /  ") }
}
