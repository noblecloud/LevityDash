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
	property real shutter: 0.042 * gale       // motion blur on the snow: the seconds of movement a flake is smeared over. None in an ordinary fall
	// Wind takes snow along far more than rain. A breeze only slants the fall; from about half of full wind it is driving snow, and at
	// full wind a blizzard, close to level and several times as fast. `sideways` is in the same measure as `pace`.
	readonly property real sideways: 3.7 * wind * (1 + 6 * wind * wind)
	readonly property real speed: Math.hypot(pace, sideways)
	readonly property real aim: Math.atan2(sideways, pace)      // the way it goes: 0 straight down, + to the right
	readonly property real swing: Math.pow(Math.max(1, speed / 6), 0.9)      // the faster the air goes by, the quicker they tumble
	readonly property real gale: { let g = Math.max(0, Math.min(1, (Math.abs(wind) - 0.35) / 0.45)); return g * g * (3 - 2 * g) }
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
	property real fallen: 0.0                 // the same for the snow, along its own way
	property real swung: 0.0                  // and for their tumbling
	// Strong wind comes in gusts: the snow surges and slackens. `surged` is the sum of that up to `t`, for a wind that holds.
	function surge(t) { return 1 + gale * (0.16 * Math.sin(0.53 * t) + 0.12 * Math.sin(1.37 * t + 1) + 0.08 * Math.sin(3.11 * t + 2)) }
	function surged(t) { return t - gale * (0.16 / 0.53 * Math.cos(0.53 * t) + 0.12 / 1.37 * Math.cos(1.37 * t + 1) + 0.08 / 3.11 * Math.cos(3.11 * t + 2)) }
	property real lastClock: 0.0
	onClockChanged: {
		if (clock < lastClock) {                    // the clock starts over, unseen: see the opacity below
			carried = 0
			fallen = 0
			swung = 0
		} else {
			carried += wind * (clock - lastClock)
			swung += swing * (clock - lastClock)
			fallen += speed * surge(clock) * (clock - lastClock)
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
				property real pace: root.speed * root.surge(time)
				property vector2d aim: Qt.vector2d(Math.cos(root.aim), Math.sin(root.aim))
				property real gale: root.gale
				property real swing: root.swing
				property real swung: root.freeze >= 0 ? root.freeze * root.swing : root.swung
				property real fallen: root.freeze >= 0 ? root.surged(root.freeze) * root.speed : root.fallen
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
