// Dew and frost playground preview (devtools/dew_playground.py): one real glass card over a sky, driven by lib/ui/dewfrost.py.
// The card is the board's own GlassEffect.qml (GlassPane.qml, ice.frag, dew_beads + dew_drops), sized and tuned like a card.
import QtQuick

Item {
	id: root

	property string nightSource: ""
	property string daySource: ""
	property real dayAmount: 0.0          // 0 night .. 1 day; crossfades the two sky pictures
	property color skyColor: "#8ea4cc"    // the glass rim colour, day or night
	property real seed: 3.0
	property real dew: 0.0
	property real dewFreeze: 0.0
	property real dewSun: 0.0
	property real ice: 0.0
	property real iceSun: 0.0
	property real rain: 0.0
	property string clock: ""
	property string note: ""
	property string title: ""
	property bool wholeWindow: false       // the glass fills the preview: no card, no margin, square corners

	readonly property real cardW: wholeWindow ? width : Math.min(width * 0.60, height * 0.56)
	readonly property real cardH: wholeWindow ? height : Math.min(height * 0.82, cardW * 1.45)
	readonly property real cardScale: Math.max(0.6, Math.min(2.0, Math.min(cardW, cardH) / 200))

	Item {
		id: sky
		anchors.fill: parent
		Image { anchors.fill: parent; source: root.nightSource; fillMode: Image.Stretch }
		Image { anchors.fill: parent; source: root.daySource; fillMode: Image.Stretch; opacity: root.dayAmount }
	}

	Text {
		x: 28; y: 20
		color: "white"
		font.pixelSize: 24
		text: root.title
	}

	GlassEffect {
		id: card
		objectName: "card"
		x: root.wholeWindow ? 0 : Math.round((root.width - width) / 2)
		y: root.wholeWindow ? 0 : Math.round((root.height - height) / 2 + 14)
		width: root.cardW
		height: root.cardH
		radius: root.wholeWindow ? 0 : Math.min(48, width * 0.11)
		backdropItem: sky
		style: "liquid"
		blur: 0.012; depth: 0.14; dispersion: 0.3; haze: 0.2
		tint: "#0a1221"; tintAmount: 0.10
		color: root.skyColor
		ice: root.ice
		iceSeed: root.seed
		iceScale: root.cardScale
		iceSun: root.iceSun
		dew: root.dew
		dewFreeze: root.dewFreeze
		dewSun: root.dewSun
		dewSeed: root.seed
		dewScale: root.cardScale
		rain: root.rain
		rainSeed: root.seed
		Column {
			anchors.centerIn: parent
			spacing: Math.max(4, parent.parent.height * 0.012)
			Text {
				anchors.horizontalCenter: parent.horizontalCenter
				color: "white"
				font.pixelSize: Math.min(parent.parent.height * 0.20, parent.parent.width * 0.24)
				font.weight: Font.Light
				text: root.clock
			}
			Text {
				anchors.horizontalCenter: parent.horizontalCenter
				color: "#e6ffffff"
				font.pixelSize: Math.min(parent.parent.height * 0.062, parent.parent.width * 0.085)
				text: root.note
			}
		}
	}
}
