// The glass pane itself: Borosilicate's liquid or frost shader over the item behind it. Use it through GlassEffect.qml, which adds the
// rain; the properties mirror the `Glass` model fields. Needs a GPU scene graph backend (with the Qt Quick `software` backend a
// ShaderEffect is not rendered, so use the `Glass` CPU item instead).
import QtQuick

ShaderEffect {
	id: pane
	property Item card: null                  // the GlassEffect
	property alias ground: backdropSource     // what is behind the card, also read by the rain
	property real radius: card.radius
	property bool squircle: card.squircle
	property real tintAmount: card.tintAmount
	property color tint: card.tint
	property real blur: card.blur
	property real depth: card.depth
	property real bend: card.bend
	property real dispersion: card.dispersion
	property real middleDispersion: card.middleDispersion
	property real saturate: card.saturate
	property real zoom: card.zoom
	property real haze: card.haze
	property real shine: card.shine
	property vector2d light: card.light
	property color color: card.color
	property real fill: card.fill
	property real vibrancy: card.vibrancy
	property real edgeBleed: card.edgeBleed
	property real blurRim: card.blurRim
	property real blurFalloff: card.blurFalloff
	property real even: card.even
	property vector2d viewSize: Qt.vector2d(width, height)
	property variant source: backdropSource

	fragmentShader: card.style === "frost" ? Qt.resolvedUrl("shaders/frost.frag.qsb") : Qt.resolvedUrl("shaders/glass.frag.qsb")

	ShaderEffectSource {
		id: backdropSource
		sourceItem: pane.card.backdropItem
		live: true
		hideSource: false
		recursive: false
		smooth: true
		visible: false
		sourceRect: {
			if (!pane.card.backdropItem) return Qt.rect(0, 0, 0, 0)
			var moved = pane.card.x + pane.card.y + pane.width + pane.height
			var p = pane.card.mapToItem(pane.card.backdropItem, 0, 0)
			return Qt.rect(p.x + 0 * moved, p.y + 0 * moved, pane.width, pane.height)
		}
	}
}
