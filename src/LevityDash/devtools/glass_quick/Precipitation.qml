// Rain and snow falling across the whole board, behind the glass cards and the text: rain, haze and driven snow in shaders/precip.frag,
// snowflakes in shaders/flakes.vert and flakes.frag.
//
// Put it over the ground picture and under the cards; give it the weather as `amount`, `snow` and `wind` (lib/ui/precipitation.py).
// At amount 0 nothing exists: no texture, no shader, no clock. While it falls, a frame is drawn at every refresh.
import QtQuick
import QtQuick.Window
import "fall.js" as Fall

Item {
	id: root

	property real amount: 0.0                 // 0 none .. 1 a downpour or a heavy fall
	property real snow: 0.0                   // share of it that is snow; between, sleet
	property real dry: 0.35                   // 0 wet snow near freezing, fat clumps .. 1 dry snow in hard frost, smaller and looser
	property real pace: 3.0 + 3.0 * amount    // how fast the snow falls: the heavier, the faster
	property real shutter: 0.042              // motion blur on the snow in a blizzard: the seconds of movement a flake is smeared over, 0 none
	property real spread: 0.45                // how much the flakes' headings differ, radians
	property real swells: 1.0                 // how strongly the air bends their ways
	property real flutter: 1.0                // how much they flutter in light wind
	property real roll: 1.0                   // how quickly they roll over
	property real size: 1.0                   // of the flakes
	property real dof: 1.0                    // depth of field on the snow: 0 all sharp, 1 slight, 2 plain to see
	property real heft: 0.5                   // what kind of rain: 0 drizzle, 0.5 steady rain, 1 a storm's fat drops
	property real wind: 0.0                   // -1 blowing to the left .. 1 to the right, a gale: what the wind keeps coming back to
	property real variance: 0.35              // how much it rises, drops and shifts around that, 0 steady .. 1 wild
	property real gustLength: 5.0             // seconds from one gust to the next, about
	property color color: "#ffffff"           // the sky's light
	property real night: 0.0                  // 0 day .. 1 night
	property real quality: 1                  // 0 two depths, 1 four, at one texture px per logical px; 2 the same at the screen's own px
	property real seed: 0.0
	property real freeze: -1                  // >= 0 holds the fall at that second (stills for a render); -1 runs it
	property real clock: 0.0
	// The wind just now and how far it has carried everything (fall.js)
	readonly property var settings: ({ wind: wind, variance: variance, gustLength: Math.max(0.5, gustLength), pace: pace, spread: spread, roll: roll, shutter: shutter })
	property var live: Fall.step(Fall.start(), settings, 0)
	readonly property var now: freeze >= 0 ? Fall.at(freeze, settings) : live
	readonly property real dip: freeze >= 0 ? 1 : Math.max(0, Math.min(1, clock / 1.5, (600 - clock) / 1.5))
	// the clock starts over every ten minutes, unseen: `dip`
	onClockChanged: if (freeze < 0) live = Fall.step(clock < live.t ? Fall.start() : live, settings, clock < live.t ? clock : clock - live.t)

	NumberAnimation on clock { running: root.amount > 0 && root.visible && root.freeze < 0; from: 0; to: 600; duration: 600000; loops: Animation.Infinite }

	Loader {
		anchors.fill: parent
		active: root.amount > 0 && root.width > 0 && root.height > 0
		sourceComponent: Item {
			clip: true      // flakes are drawn where they are, off the edge too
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
				// With no rain in it there is only haze, and half of that will do.
				readonly property real small: root.snow < 1 ? 1 : 0.5
				layer.enabled: root.quality < 2 && Screen.devicePixelRatio > small
				layer.textureSize: Qt.size(Math.ceil(width * small), Math.ceil(height * small))
				layer.smooth: true
				property variant atlas: atlasImage
				property vector2d viewSize: Qt.vector2d(width, height)
				property color color: root.color
				property real amount: root.amount
				property real snow: root.snow
				property vector2d gone: Qt.vector2d(root.now.goneX, root.now.goneY)
				property real gale: root.now.gale
				property real heft: root.heft
				property real wind: root.now.wind
				property real night: root.night
				property real quality: root.quality
				property real seed: root.seed
				property real drift: root.now.carried
				opacity: root.dip
				property real time: root.freeze >= 0 ? root.freeze : root.clock
				fragmentShader: Qt.resolvedUrl("shaders/precip.frag.qsb")
			}
			ShaderEffect {
				id: flakes
				// At the screen's own pixels: only those under a flake are drawn.
				anchors.fill: parent
				visible: root.snow > 0
				// The box they move in is 660 px larger than the screen (flakes.vert). 1.856e-3 px^-2: the flakes of all four depths in the heaviest fall. The mesh cannot have more than 65535 corners.
				property real count: Math.min(8190, Math.ceil((width + 660) * (height + 660) * 1.856e-3))
				mesh: GridMesh { resolution: Qt.size(4 * flakes.count - 1, 1) }
				property variant atlas: atlasImage
				property vector2d viewSize: Qt.vector2d(width, height)
				property color color: root.color
				property vector2d going: Qt.vector2d(root.now.goingX, root.now.goingY)
				property vector2d gone: Qt.vector2d(root.now.goneX, root.now.goneY)
				property vector2d strewn: Qt.vector2d(root.now.strewnX, root.now.strewnY)
				property real run: root.now.run
				property real spread: root.spread
				property real swells: root.swells
				property real flutter: root.flutter
				property real size: root.size
				property real white: root.amount * root.snow
				property real night: root.night
				property real quality: root.quality
				property real seed: root.seed
				property real dry: root.dry
				property real gale: root.now.gale
				property real swing: root.now.swing
				property real swung: root.now.swung
				property real shutter: root.now.shutter
				property real grain: Screen.devicePixelRatio
				property real dof: root.dof
				opacity: root.dip
				vertexShader: Qt.resolvedUrl("shaders/flakes.vert.qsb")
				fragmentShader: Qt.resolvedUrl("shaders/flakes.frag.qsb")
			}
		}
	}
}
