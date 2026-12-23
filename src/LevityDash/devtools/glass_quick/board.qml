// Glass for the board prototype: one card, placed by the QPainter board through `cardX/Y/W/H`. Sky comes from an image provider fed by the board.
import QtQuick

Item {
	id: root
	property real cardX: 0
	property real cardY: 0
	property real cardW: 420
	property real cardH: 260
	property int skyRev: 0
	property bool textureMode: false   // true: the card's content is a texture in this scene (one window, one frame), no board layer
	property int period: 0
	property bool dragActive: false

	Image {
		id: sky
		anchors.fill: parent
		source: "image://ground/" + root.skyRev
		cache: false
		fillMode: Image.Stretch
		smooth: true
	}
	GlassEffect {
		id: lens
		x: root.textureMode ? card.x : root.cardX; y: root.textureMode ? card.y : root.cardY; width: root.cardW; height: root.cardH
		radius: 56
		backdropItem: sky
		style: "liquid"
		blur: 0.003; depth: 0.25; dispersion: 0.7; haze: 0.08
		tint: "#0a1221"; tintAmount: 0.10
	}

	// Texture mode: content image and drag live in the same scene as the lens, so they cannot disagree.
	Item {
		id: card
		visible: root.textureMode
		x: 40; y: root.height / 2 - 130; width: root.cardW; height: root.cardH
		Image { anchors.fill: parent; source: root.textureMode ? "image://cardface/1" : ""; cache: true }
		DragHandler { id: drag; onActiveChanged: root.dragActive = active }
		SequentialAnimation on x {
			running: root.textureMode && root.period > 0 && !drag.active
			loops: Animation.Infinite
			NumberAnimation { to: root.width - 460; duration: root.period; easing.type: Easing.InOutQuad }
			NumberAnimation { to: 40; duration: root.period; easing.type: Easing.InOutQuad }
		}
		property real shownX: x
		property real shownY: y
	}
}
