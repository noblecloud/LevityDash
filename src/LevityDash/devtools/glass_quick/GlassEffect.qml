// Borosilicate QML GPU path: liquid or frost glass over the item behind it, with optional rain on it.
//
// Give it the item drawn behind (`backdropItem`): the pane follows that item's live pixels and refracts them (GlassPane.qml).
// Rain is drawn over the pane, not in its shader: while it rains the finished pane is kept as a picture and is only redrawn when the
// ground or the card changes, the drops that sit still are baked `rainRate` times a second, and only the running ones are drawn
// every frame. A dry card has none of this.
// Frost (`ice`) grows in from the edges and corners as a matte crystalline cover until the whole pane is frosted over. It is
// drawn into the same kept picture, so while the ice and the ground stay as they are a frozen card costs nothing per frame; a
// card without ice has none of it either.
import QtQuick

Item {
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
	property real rainQuality: 2.0           // 0 beads, 1 + running drops, 2 + runners of two sizes and a second bead layer
	property real rainScale: 1.0             // drop size, 1 for a card of about 200 px on the short side
	property real rainSeed: 0.0
	property real rainRate: 10               // how often the resting drops are drawn again, per second
	property real rainDetail: 1.5            // texture px per logical px for the resting drops, never more than the screen has
	property real rainFreeze: -1             // >= 0 holds the rain at that second (stills for a render); -1 runs it
	property real rainClock: 0.0
	property real rainTime: rainFreeze >= 0 ? rainFreeze : rainClock
	NumberAnimation on rainClock { running: root.rain > 0 && root.rainFreeze < 0; from: 0; to: 3600; duration: 3600000; loops: Animation.Infinite }

	property real ice: 0.0                   // 0 none .. 1 the pane frosted over; 0 costs nothing
	property real iceSeed: rainSeed          // which ice: cards with different seeds do not look alike
	property real iceScale: 1.0              // size of the fronds, 1 for a card of about 200 px on the short side

	property real dew: 0.0                   // morning dew, 0 none .. 1 a dense mist of beads over the whole pane; 0 costs nothing
	property real dewFreeze: 0.0             // 0 clear beads .. 1 frozen pearls (beads that froze after forming as dew)
	property real dewSun: 0.0                // 0..1 the sun on the beads: the sunny edge dries first, the glints catch it
	property real dewScale: 1.0              // bead size, 1 for a card of about 200 px on the short side
	property real dewSeed: rainSeed          // which beads: cards with different seeds do not look alike
	property real iceSun: dewSun             // the sun on the frost: it retreats from the side facing the sun

	property bool keep: false                // keep the finished pane as a picture although it is dry: for when the window redraws anyway (Precipitation.qml)

	visible: root.backdropItem !== null && root.width > 0 && root.height > 0

	Item {
		id: picture
		anchors.fill: parent
		layer.enabled: root.keep || root.rain > 0 || root.ice > 0 || root.dew > 0
		layer.smooth: true

		GlassPane {
			id: pane
			card: root
			anchors.fill: parent
		}

		ShaderEffect {
			anchors.fill: parent; visible: root.dew > 0
			property variant source: pane.ground
			property vector2d viewSize: pane.viewSize
			property color color: root.color
			property real radius: root.radius
			property bool squircle: root.squircle
			property real dew: Math.min(root.dew, 1.0)
			property real dewSeed: root.dewSeed
			fragmentShader: Qt.resolvedUrl("shaders/film.frag.qsb")
		}

		Loader {
			anchors.fill: parent
			active: root.ice > 0
			sourceComponent: Item {
				Image { id: edgeImage; source: Qt.resolvedUrl("textures/ice_edge.png"); visible: false; smooth: true; mipmap: true }
				Image { id: cornerImage; source: Qt.resolvedUrl("textures/ice_corner.png"); visible: false; smooth: true; mipmap: true }
				Image { id: grainImage; source: Qt.resolvedUrl("textures/ice_grain.png"); visible: false; smooth: true; mipmap: true }
				ShaderEffectSource {
					id: grainTile
					sourceItem: grainImage
					wrapMode: ShaderEffectSource.Repeat
					live: false
					visible: false
					smooth: true
					mipmap: true
					textureSize: Qt.size(512, 512)
				}
				ShaderEffect {
					anchors.fill: parent
					property variant source: pane.ground
					property variant edgeMap: edgeImage
					property variant cornerMap: cornerImage
					property variant grainMap: grainTile
					property vector2d viewSize: pane.viewSize
					property vector2d light: root.light
					property color color: root.color
					property real radius: root.radius
					property bool squircle: root.squircle
					property real ice: Math.min(root.ice, 1.0)
					property real iceScale: Math.max(root.iceScale, 0.1)
					property real iceSeed: root.iceSeed
					property real iceSun: Math.max(0.0, Math.min(1.0, root.iceSun))
					fragmentShader: Qt.resolvedUrl("shaders/ice.frag.qsb")
				}
			}
		}
	}

	Loader {
		// Morning dew: the bead field is baked (live: false) and only changes when the amount or the sun does; lighting the
		// beads is a cheap read of that texture and the pane's ground, like the rain's resting drops.
		anchors.fill: parent
		active: root.dew > 0
		sourceComponent: Item {
			ShaderEffect {
				id: dewField
				anchors.fill: parent
				blending: false
				property vector2d viewSize: pane.viewSize
				property vector2d light: root.light
				property real dew: Math.min(root.dew, 1.0)
				property real dewSun: Math.max(0.0, Math.min(1.0, root.dewSun))
				property real dewScale: Math.max(root.dewScale, 0.1)
				property real dewSeed: root.dewSeed
				property real rainScale: 0
				property real rainTime: 0
				property real rainSeed: 0
				fragmentShader: Qt.resolvedUrl("shaders/dew_beads.frag.qsb")
			}
			ShaderEffectSource {
				id: dewTexture
				sourceItem: dewField
				hideSource: true
				visible: false
				live: false
				smooth: true
				readonly property real detail: Math.max(1.0, Screen.devicePixelRatio)
				textureSize: Qt.size(Math.ceil(root.width * detail), Math.ceil(root.height * detail))
				// live: false means the bead field is only rebuilt when asked; its inputs can change at any time.
				Connections {
					target: root
					function onDewChanged() { dewTexture.scheduleUpdate() }
					function onDewSunChanged() { dewTexture.scheduleUpdate() }
					function onLightChanged() { dewTexture.scheduleUpdate() }
					function onDewScaleChanged() { dewTexture.scheduleUpdate() }
					function onDewSeedChanged() { dewTexture.scheduleUpdate() }
				}
			}
			ShaderEffect {
				anchors.fill: parent
				property variant source: pane.ground
				property variant beads: dewTexture
				property vector2d viewSize: pane.viewSize
				property vector2d light: root.light
				property color tint: root.tint
				property color color: root.color
				property real radius: root.radius
				property bool squircle: root.squircle
				property real tintAmount: root.tintAmount
				property real dispersion: root.dispersion
				property real saturate: root.saturate
				property real zoom: root.zoom
				property real haze: root.haze
				property real shine: root.shine
				property real dew: Math.min(root.dew, 1.0)
				property real dewFreeze: Math.max(0.0, Math.min(1.0, root.dewFreeze))
				property real dewSun: Math.max(0.0, Math.min(1.0, root.dewSun))
				property real dewScale: Math.max(root.dewScale, 0.1)
				property real dewSeed: root.dewSeed
				property real rainScale: 0
				property real rainTime: 0
				property real rainSeed: 0
				fragmentShader: Qt.resolvedUrl("shaders/dew_drops.frag.qsb")
			}
		}
	}

	Loader {
		anchors.fill: parent
		active: root.rain > 0
		sourceComponent: Item {
			ShaderEffect {
				id: beadField
				anchors.fill: parent
				blending: false
				property vector2d viewSize: pane.viewSize
				property real rain: root.rain
				property real rainScale: root.rainScale
				property real rainQuality: root.rainQuality
				property real rainSeed: root.rainSeed
				// Steps `rainRate` times a second, each card at its own moment so they do not all bake in one frame. One step ahead of the
				// clock: a bead is gone just before the runner's body covers it, never left standing behind it.
				readonly property real offset: (root.rainSeed * 0.618) % 1
				property real rainTime: (Math.floor(root.rainTime * root.rainRate + offset) - offset + 1) / root.rainRate
				fragmentShader: Qt.resolvedUrl("shaders/rain_beads.frag.qsb")
			}
			ShaderEffectSource {
				id: beadTexture
				sourceItem: beadField
				hideSource: true
				visible: false
				smooth: true
				readonly property real detail: Math.min(root.rainDetail, Screen.devicePixelRatio)
				textureSize: Qt.size(Math.ceil(root.width * detail), Math.ceil(root.height * detail))
			}
			ShaderEffect {
				anchors.fill: parent
				property variant source: pane.ground
				property variant beads: beadTexture
				property vector2d viewSize: pane.viewSize
				property vector2d light: root.light
				property color tint: root.tint
				property color color: root.color
				property real radius: root.radius
				property bool squircle: root.squircle
				property real tintAmount: root.tintAmount
				property real dispersion: root.dispersion
				property real saturate: root.saturate
				property real zoom: root.zoom
				property real haze: root.haze
				property real shine: root.shine
				property real rain: root.rain
				property real rainTime: root.rainTime
				property real rainScale: root.rainScale
				property real rainQuality: root.rainQuality
				property real rainSeed: root.rainSeed
				fragmentShader: Qt.resolvedUrl("shaders/rain_drops.frag.qsb")
			}
		}
	}
}
