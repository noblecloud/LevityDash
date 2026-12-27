// The precipitation look sheet (devtools/glass_quick_precip.py): sky, the falling layer, a clock and the home board's four cards.
import QtQuick

Item {
	id: root
	property string skySource: ""
	property alias amount: fall.amount
	property alias snow: fall.snow
	property alias wind: fall.wind
	property alias dry: fall.dry
	property alias heft: fall.heft
	property alias shutter: fall.shutter
	property alias dof: fall.dof
	property alias variance: fall.variance
	property alias gustLength: fall.gustLength
	property alias skyColor: fall.color
	property alias night: fall.night
	property alias quality: fall.quality
	property alias freeze: fall.freeze
	property real ice: 0.0            // frost on the cards
	property real rain: 0.0           // drops on the cards
	property bool keep: true          // cards keep their finished pane while something falls, as the board should
	property bool everyFrame: false   // a speck that never stops, so a dry scene draws frames too (a still scene draws none)

	Image { id: sky; anchors.fill: parent; source: root.skySource; fillMode: Image.Stretch }
	Precipitation { id: fall; anchors.fill: parent; seed: 2 }
	Text {
		x: root.width * 0.11; y: root.height * 0.13
		color: "white"; font.pixelSize: root.height * 0.26; font.weight: Font.Light; text: "10:42"
	}
	Text {
		x: root.width * 0.115; y: root.height * 0.45
		color: "#e8ffffff"; font.pixelSize: root.height * 0.035; text: "Wednesday  ·  Feels like " + (root.ice > 0 ? "-14°" : "3°") + "  ·  Wind 18 km/h"
	}
	Repeater {
		model: 4
		GlassEffect {
			id: card
			readonly property real cw: root.width * 0.7728 / 4 - 12
			x: (root.width - 4 * cw - 3 * 12) / 2 + index * (cw + 12); y: root.height * 0.64
			width: cw; height: root.height * 0.295
			radius: 28
			backdropItem: sky
			style: "liquid"
			blur: 0.012; depth: 0.14; dispersion: 0.3; haze: 0.2
			tint: "#0a1221"; tintAmount: 0.10
			color: fall.color
			keep: root.keep && fall.amount > 0
			ice: root.ice; iceSeed: 4 + index * 3; iceScale: Math.min(cw, height) / 200
			rain: root.rain; rainSeed: 4 + index; rainScale: Math.min(cw, height) / 200; rainFreeze: fall.freeze
			Column {
				anchors.centerIn: parent
				spacing: 6
				Text { anchors.horizontalCenter: parent.horizontalCenter; color: "#d0ffffff"; font.pixelSize: card.height * 0.09; text: ["Temperature", "Humidity", "Wind", "Pressure"][index] }
				Text { anchors.horizontalCenter: parent.horizontalCenter; color: "white"; font.pixelSize: card.height * 0.28; text: [root.ice > 0 ? "-9°" : "4°", "87%", "18", "1008"][index] }
			}
		}
	}
	Rectangle {
		visible: root.everyFrame; width: 2; height: 2; color: "#40808080"
		NumberAnimation on x { running: root.everyFrame; from: 0; to: 20; duration: 700; loops: Animation.Infinite }
	}
}
