// One temperature as lava, ice or stone on the Quick board (canvas/quickthermal.py). Loads the pictures of a new number off the
// GUI thread behind the one on show, and only then fades it in, so a new reading neither blinks nor holds up a frame.
import QtQuick
import "../lava_quick"

Item {
	id: value
	property Item groundItem: null
	property point origin: Qt.point(x, y)   // where this item is on `groundItem`
	property rect before: Qt.rect(0, 0, width, height)   // where the number before stood, seen from here: it stays there while the new one covers it
	property real clock: 0
	property var made: null                 // {look, folder, props, hang}, or null for nothing
	property real rising: 0.5               // 1 when the number on show is higher than the one before, 0 when it is lower: stone that warms glows otherwise than lava that cools
	property real last: NaN
	Behavior on rising { NumberAnimation { duration: 500 } }
	property real floor: 1.7
	property real inner: 0                  // light the ice gives off itself
	Behavior on inner { NumberAnimation { duration: 3000 } }
	property int front: -1                  // which of the two holds the number on show
	readonly property bool lively: [first, second].some(slot => slot.visible && slot.item !== null && slot.item.lively === true)
	signal shown(bool there)

	onMadeChanged: take()
	Component.onCompleted: take()

	function take() {
		if (made && made.props && made.props.celsius !== undefined) {
			if (made.props.celsius !== last && !isNaN(last)) rising = made.props.celsius > last ? 1 : 0
			last = made.props.celsius
		}
		if (!made) {
			first.made = second.made = null
			if (front >= 0) { front = -1; shown(false) }
			return
		}
		var now = front === 0 ? first : front === 1 ? second : null
		var back = front === 0 ? second : first
		if (now && now.made && now.made.folder === made.folder) { back.made = null; return }   // back to the number on show before the new one was up
		if (!back.made || back.made.folder !== made.folder) back.made = made
	}
	function up(index) {
		if (front === index) return
		var first_ = front < 0
		front = index
		if (first_) shown(true)
	}

	component Slot: Loader {
		id: slot
		property int index: 0
		property var made: null
		readonly property bool ready: item !== null && item.ready
		readonly property bool old: made !== null && value.made !== null && made.folder !== value.made.folder
		readonly property point origin: Qt.point(value.origin.x + x, value.origin.y + y)
		x: old ? value.before.x : 0
		y: old ? value.before.y : 0
		width: old ? value.before.width : value.width
		height: old ? value.before.height : value.height
		z: value.front === index ? 1 : 0
		opacity: value.front === index ? 1 : 0
		visible: opacity > 0
		sourceComponent: made === null ? null : made.look === "rock" ? rock : made.look === "ice" ? ice : lava
		onReadyChanged: if (ready) value.up(index)
		Behavior on opacity {
			enabled: value.front === slot.index   // the new one fades in over the old, which goes when it is covered
			NumberAnimation { duration: 500; easing.type: Easing.InOutQuad; onRunningChanged: if (!running) value.settle() }
		}
		Component {
			id: rock
			Rock {
				groundItem: value.groundItem; origin: slot.origin; background: true; baked: slot.made.folder
				props: slot.made.props; clock: value.clock; inner: value.inner; rising: value.rising
			}
		}
		Component {
			id: lava
			Lava {
				groundItem: value.groundItem; origin: slot.origin; background: true
				baked: slot.made.folder; hang: Qt.vector4d(...slot.made.hang); clock: value.clock; floor: value.floor
			}
		}
		Component {
			id: ice
			Ice {
				groundItem: value.groundItem; origin: slot.origin; background: true
				baked: slot.made.folder; inner: value.inner
				powder: slot.made.props.powder; rim: slot.made.props.rim; wet: slot.made.props.wet; bevel: slot.made.props.bevel
			}
		}
	}
	function settle() {
		var old = front === 0 ? second : first
		if (front >= 0 && made && (front === 0 ? first : second).made.folder === made.folder) old.made = null
	}
	Slot { id: first; index: 0 }
	Slot { id: second; index: 1 }
}
