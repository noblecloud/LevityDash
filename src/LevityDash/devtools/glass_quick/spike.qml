// Spike: Borosilicate's GlassEffect (a ShaderEffect) refracting a sky picture, cards sliding, on Qt Quick's RHI scene graph.
// Everything is drawn by one scene graph in one window: no read-back, no widget compositing. Run it with `../glass_quick_spike.py`.
import QtQuick

Item {
	id: root
	property int cards: 1
	property string skySource: ""
	property bool glass: true
	property real period: 2400

	Image {
		id: sky
		anchors.fill: parent
		source: root.skySource
		fillMode: Image.Stretch
		smooth: true
	}

	Repeater {
		model: root.glass ? root.cards : 0
		GlassEffect {
			id: card
			property real lane: index / Math.max(1, root.cards)
			width: 420
			height: 260
			y: root.cards > 1 ? 60 + index * (root.height - 380) / (root.cards - 1) : (root.height - 260) / 2
			radius: 56
			backdropItem: sky
			style: "liquid"
			blur: 0.003
			depth: 0.25
			dispersion: 0.7
			haze: 0.08
			tint: "#0a1221"
			tintAmount: 0.10
			SequentialAnimation on x {
				loops: Animation.Infinite
				NumberAnimation { from: 40; to: root.width - 460; duration: root.period * (1 + index * 0.15); easing.type: Easing.InOutQuad }
				NumberAnimation { from: root.width - 460; to: 40; duration: root.period * (1 + index * 0.15); easing.type: Easing.InOutQuad }
			}
		}
	}

	// Always something moving, so even `--no-glass` draws frames (a static scene never redraws: no frames, no baseline).
	Rectangle {
		id: ticker
		width: 24; height: 24; radius: 12
		color: "white"
		y: 18
		SequentialAnimation on x {
			loops: Animation.Infinite
			NumberAnimation { from: 200; to: root.width - 60; duration: 3000 }
			NumberAnimation { from: root.width - 60; to: 200; duration: 3000 }
		}
	}

	// A little text on top, so the scene has something the glass is not.
	Text {
		x: 24; y: 18
		color: "white"
		font.pixelSize: 28
		text: root.glass ? ("glass x" + root.cards) : "no glass"
	}
}
