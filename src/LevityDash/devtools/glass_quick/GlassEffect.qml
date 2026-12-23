// Borosilicate QML GPU path: liquid or frost glass over the item behind it, as a ShaderEffect.
//
// Give it the item drawn behind (`backdropItem`); the internal ShaderEffectSource follows that item's live pixels and
// the fragment shader refracts them. Properties mirror the `Glass` model fields. Needs a GPU scene graph backend
// (Metal, Vulkan, D3D or OpenGL); with the Qt Quick `software` backend ShaderEffect is not rendered, so use the `Glass`
// CPU item instead.
import QtQuick

ShaderEffect {
	id: root

	property Item backdropItem: null
	property string style: "liquid"           // "liquid" or "frost"

	property real radius: 20
	property bool squircle: true
	property real tintAmount: style === "frost" ? 0.20 : 0.22
	property color tint: style === "frost" ? "#0a1221" : "#ffffff"
	property real blur: style === "frost" ? 0.045 : 0.003
	property real depth: 0.35
	property real bend: 1.0
	property real dispersion: 0.6
	property real middleDispersion: 1.0
	property real saturate: 1.5
	property real zoom: 1.06
	property real haze: 0.5
	property real shine: 1.0
	property vector2d light: Qt.vector2d(-0.672, -0.740)
	property color color: "#ffffff"
	property real fill: 0.35
	property real vibrancy: 0.0
	property real edgeBleed: 0.0
	property real blurRim: 0.0
	property real blurFalloff: 0.15
	property real even: 0.0
	property real rain: 0.0                  // 0 dry .. 1 a downpour; 0 costs nothing
	property real rainQuality: 2.0           // 0 beads, 1 + running drops, 2 + trails of two sizes and a second bead layer
	property real rainScale: 1.0             // drop size, 1 for a card of about 200 px on the short side
	property real rainSeed: 0.0
	property real rainFreeze: -1             // >= 0 holds the rain at that second (stills for a render); -1 runs it
	property real rainClock: 0.0
	property real rainTime: rainFreeze >= 0 ? rainFreeze : rainClock
	NumberAnimation on rainClock { running: root.rain > 0 && root.rainFreeze < 0; from: 0; to: 3600; duration: 3600000; loops: Animation.Infinite }
	property vector2d viewSize: Qt.vector2d(width, height)

	property variant source: backdropSource

	visible: root.backdropItem !== null && root.width > 0 && root.height > 0
	fragmentShader: root.style === "frost" ? Qt.resolvedUrl("shaders/frost.frag.qsb") : Qt.resolvedUrl("shaders/glass.frag.qsb")

	ShaderEffectSource {
		id: backdropSource
		sourceItem: root.backdropItem
		live: true
		hideSource: false
		recursive: false
		smooth: true
		visible: false
		sourceRect: {
			if (!root.backdropItem) return Qt.rect(0, 0, 0, 0)
			var p = root.mapToItem(root.backdropItem, 0, 0)
			var moved = root.x + root.y + root.width + root.height
			return Qt.rect(p.x + 0 * moved, p.y + 0 * moved, root.width, root.height)
		}
	}
}
