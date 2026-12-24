// Rain and snow falling across the whole board, behind the glass cards and the text (shaders/precip.frag).
//
// Put it over the ground picture and under the cards; give it the weather as `amount`, `snow` and `wind` (lib/ui/precipitation.py).
// At amount 0 nothing exists: no texture, no shader, no clock. While it falls, a frame is drawn at every refresh.
import QtQuick
import QtQuick.Window

Item {
	id: root

	property real amount: 0.0                 // 0 none .. 1 a downpour or a heavy fall
	property real snow: 0.0                   // share of it that is snow; between, sleet
	property real dry: 0.35                   // 0 wet snow near freezing, fat clumps .. 1 dry snow in hard frost, smaller and looser
	property real pace: 3.0 + 3.0 * amount    // how fast the snow falls: the heavier, the faster
	property real shutter: 0.0                // motion blur on the snow: the seconds of movement a flake is smeared over, 0 none
	property real heft: 0.5                   // what kind of rain: 0 drizzle, 0.5 steady rain, 1 a storm's fat drops
	property real wind: 0.0                   // -1 blowing to the left .. 1 to the right
	property color color: "#ffffff"           // the sky's light
	property real night: 0.0                  // 0 day .. 1 night
	property real quality: 1                  // 0 two depths, 1 four, at one texture px per logical px; 2 the same at the screen's own px
	property real seed: 0.0
	property real freeze: -1                  // >= 0 holds the fall at that second (stills for a render); -1 runs it
	property real clock: 0.0
	// How far the wind has carried the fall, in seconds of full wind: added up, so that a change of wind bends the path from here on
	// and does not move everything already in the air.
	property real carried: 0.0
	property real fallen: 0.0                 // the same for the pace of the snow
	property real lastClock: 0.0
	onClockChanged: {
		if (clock < lastClock) {                    // the clock starts over, unseen: see the opacity below
			carried = 0
			fallen = 0
		} else {
			carried += wind * (clock - lastClock)
			fallen += pace * (clock - lastClock)
		}
		lastClock = clock
	}

	NumberAnimation on clock { running: root.amount > 0 && root.visible && root.freeze < 0; from: 0; to: 600; duration: 600000; loops: Animation.Infinite }

	Loader {
		anchors.fill: parent
		active: root.amount > 0 && root.width > 0 && root.height > 0
		sourceComponent: Item {
			Image {
				id: atlasImage
				source: Qt.resolvedUrl("precip_atlas.png")
				visible: false
				smooth: true
				mipmap: true
			}
			ShaderEffect {
				anchors.fill: parent
				// Rain is drawn small and scaled up on a dense screen: it is soft and moving, and a quarter of the pixels.
				layer.enabled: root.quality < 2 && Screen.devicePixelRatio > 1
				// Snow has edges to see, so it gets half as many again each way; all of them cost lev a third of its frames.
				readonly property real shrunk: root.snow > 0 ? Math.min(1.5, Screen.devicePixelRatio) : 1
				property real grain: layer.enabled ? shrunk : Screen.devicePixelRatio
				layer.textureSize: Qt.size(Math.ceil(width * shrunk), Math.ceil(height * shrunk))
				layer.smooth: true
				property variant atlas: atlasImage
				property vector2d viewSize: Qt.vector2d(width, height)
				property color color: root.color
				property real amount: root.amount
				property real snow: root.snow
				property real pace: root.pace
				property real fallen: root.freeze >= 0 ? root.freeze * root.pace : root.fallen
				property real dry: root.dry
				property real heft: root.heft
				property real shutter: root.shutter
				property real wind: root.wind
				property real night: root.night
				property real quality: root.quality
				property real seed: root.seed
				property real drift: root.freeze >= 0 ? root.freeze * root.wind : root.carried
				opacity: root.freeze >= 0 ? 1 : Math.max(0, Math.min(1, root.clock / 1.5, (600 - root.clock) / 1.5))
				property real time: root.freeze >= 0 ? root.freeze : root.clock
				fragmentShader: Qt.resolvedUrl("shaders/precip.frag.qsb")
			}
		}
	}
}
