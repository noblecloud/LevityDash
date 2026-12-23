// The app's glass layer (lib/ui/frontends/PySide/canvas/glassquick.py): the ground picture, then one GlassEffect per glass card.
// `cards` is a list of {x, y, w, h, r, opacity, depth, dispersion, haze, tint, tintAmount, blur, zoom, shine, lx, ly, color}.
import QtQuick

Item {
	id: root
	property var cards: []
	property var faces: []
	property int skyRev: 0

	Image {
		id: sky
		anchors.fill: parent
		source: "image://ground/" + root.skyRev
		cache: false
		fillMode: Image.Stretch
		smooth: true
	}
	Repeater {
		model: root.cards
		GlassEffect {
			x: modelData.x; y: modelData.y; width: modelData.w; height: modelData.h
			opacity: modelData.opacity
			radius: modelData.r
			backdropItem: sky
			style: "liquid"
			depth: modelData.depth; dispersion: modelData.dispersion; haze: modelData.haze
			tint: modelData.tint; tintAmount: modelData.tintAmount
			blur: modelData.blur; zoom: modelData.zoom; shine: modelData.shine
			light: Qt.vector2d(modelData.lx, modelData.ly)
			color: modelData.color
			even: modelData.even
		}
	}
	// Stage two: each card's (or band's) content, drawn here instead of on the board, so lens and content move in one frame.
	Repeater {
		model: root.faces
		Image {
			x: modelData.x; y: modelData.y; width: modelData.w; height: modelData.h
			opacity: modelData.opacity
			source: "image://faces/" + modelData.id + "/" + modelData.rev
			cache: false
		}
	}
}
