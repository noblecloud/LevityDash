// Glass for the board prototype: one card, placed by the QPainter board through `cardX/Y/W/H`. Sky comes from an image provider fed by the board.
import QtQuick

Item {
	id: root
	property real cardX: 0
	property real cardY: 0
	property real cardW: 420
	property real cardH: 260
	property int skyRev: 0

	Image {
		id: sky
		anchors.fill: parent
		source: "image://ground/" + root.skyRev
		cache: false
		fillMode: Image.Stretch
		smooth: true
	}
	GlassEffect {
		x: root.cardX; y: root.cardY; width: root.cardW; height: root.cardH
		radius: 56
		backdropItem: sky
		style: "liquid"
		blur: 0.003; depth: 0.25; dispersion: 0.7; haze: 0.08
		tint: "#0a1221"; tintAmount: 0.10
	}
}
