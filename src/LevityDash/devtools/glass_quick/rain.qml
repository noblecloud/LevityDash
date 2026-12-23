// Rain-on-glass look sheet (devtools/glass_quick_rain.py): cards at different rain, over one sky picture.
import QtQuick

Item {
	id: root
	property string skySource: ""
	property var amounts: [0.0, 0.25, 0.6, 1.0]
	property real freeze: 4.0
	property int quality: 2
	property real cardW: 330
	property real cardH: 420
	property real cardR: 48
	property real scale_: 1.0
	property real rate: 10
	property real detail: 1.5
	property bool everyFrame: false   // a speck that never stops, so a dry pane draws frames too (a still scene draws none)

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
			rain: root.amounts[index]
			rainQuality: root.quality
			rainSeed: 3 + index
			rainFreeze: root.freeze
			rainScale: root.scale_; rainRate: root.rate; rainDetail: root.detail
		}
	}
	Rectangle {
		visible: root.everyFrame; width: 2; height: 2; color: "#40808080"
		NumberAnimation on x { running: root.everyFrame; from: 0; to: 20; duration: 700; loops: Animation.Infinite }
	}
	Text { x: 30; y: 20; color: "white"; font.pixelSize: 26; text: "rain  " + root.amounts.join("  /  ") }
}
