// One temperature as lava, ice or stone on the Quick board (canvas/quickthermal.py). Loads the pictures of a new number off the
// GUI thread behind the one on show, and only then fades it in, so a new reading neither blinks nor holds up a frame. Stone numbers
// glide their state here and crumble into the next number; near the lava end both stone and lava are drawn and cross-dissolved.
import QtQuick
import "../lava_quick"

Item {
	id: value
	property Item groundItem: null
	property point origin: Qt.point(x, y)   // where this item is on `groundItem`
	property rect before: Qt.rect(0, 0, width, height)   // where the number before stood, seen from here: it stays there while the new one covers it
	property real clock: 0
	property var made: null                 // {look, folder, props, hang}, or null for nothing
	property var rowState: null             // stone: the twelve target channels
	property var rowFrom: null              // stone: the state the first glide starts from
	property real rowHot: 0                 // stone: how much lava shows through near the lava end
	property var rowLava: null              // stone: the lava pictures for that hand-over
	property int rowSeed: 1
	property real floor: 1.7
	property real inner: 0                  // light the ice gives off itself
	Behavior on inner { NumberAnimation { duration: 3000 } }
	property int front: -1                  // which of the two holds the number on show
	readonly property bool lively: [first, second].some(slot => slot.visible && slot.item !== null && slot.item.lively === true)
	signal shown(bool there)

	onMadeChanged: take()
	Component.onCompleted: take()

	function take() {
		if (!made) {
			first.made = second.made = null
			if (front >= 0) { front = -1; shown(false) }
			return
		}
		var now = front === 0 ? first : front === 1 ? second : null
		var back = front === 0 ? second : first
		if (now && now.made && now.made.folder === made.folder) { back.made = null; return }   // back to the number on show before the new one was up
		if (made.look === "stone" && now && now.made && now.made.look === "stone") {           // same stone digit crumbles into the next number
			back.made = null
			now.made = made
			return
		}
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
		property string bakedFolder: ""
		property string nextFolder: ""
		property real swap: 0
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
		sourceComponent: made === null ? null : made.look === "stone" ? (bakedFolder === "" ? null : stoneLook) : made.look === "rock" ? (bakedFolder === "" ? null : rockLook) : made.look === "ice" ? ice : lava
		onMadeChanged: {
			if (!made) { bakedFolder = ""; nextFolder = ""; swap = 0; return }
			if (made.look === "rock") {
				bakedFolder = made.folder
			} else if (made.look === "stone") {
				if (bakedFolder === "") bakedFolder = made.folder
				else if (bakedFolder !== made.folder && nextFolder !== made.folder) { nextFolder = made.folder; swapAnim.restart() }
			}
		}
		Component.onCompleted: if (made && (made.look === "stone" || made.look === "rock") && bakedFolder === "") bakedFolder = made.folder
		NumberAnimation { id: swapAnim; target: slot; property: "swap"; from: 0; to: 1; duration: 800; easing.type: Easing.InOutQuad
			onFinished: { slot.bakedFolder = slot.nextFolder; slot.nextFolder = ""; slot.swap = 0 } }
		onReadyChanged: if (ready) value.up(index)
		Behavior on opacity {
			enabled: value.front === slot.index   // the new one fades in over the old, which goes when it is covered
			NumberAnimation { duration: 500; easing.type: Easing.InOutQuad; onRunningChanged: if (!running) value.settle() }
		}
		Component {
			id: rockLook
			Rock { groundItem: value.groundItem; origin: slot.origin; background: true; baked: slot.made.folder }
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
		Component {
			id: stoneLook
			Item {
				id: wrap
				readonly property bool lavaUp: lavaItem.active
				property bool ready: stoneItem.ready && (!lavaUp || (lavaItem.item !== null && lavaItem.item.ready))
				property bool lively: (stoneItem.visible && (stoneItem.gliding || stoneItem.molten > 0.05 || stoneItem.rime > 0.05 || stoneItem.drip > 0.05 || slot.swap > 0)) || (lavaUp && lavaItem.item !== null && lavaItem.item.lively === true)
				Loader {
					id: lavaItem
					anchors.fill: parent
					active: slot.made !== null && value.rowLava !== null && value.rowLava !== undefined && value.rowHot > 0.01
					opacity: active ? value.rowHot : 0
					sourceComponent: Component {
						Lava {
							groundItem: value.groundItem; origin: slot.origin; background: true
							baked: value.rowLava ? value.rowLava.folder : ""
							hang: value.rowLava ? Qt.vector4d(value.rowLava.hang[0][0], value.rowLava.hang[0][1], value.rowLava.hang[1][0], value.rowLava.hang[1][1]) : Qt.vector4d(-9, 0, -9, 0)
							clock: value.clock; floor: value.floor
						}
					}
				}
				Stone {
					id: stoneItem
					anchors.fill: parent
					opacity: lavaItem.active ? 1.0 - value.rowHot : 1.0
					groundItem: value.groundItem; origin: slot.origin; background: true
					baked: slot.bakedFolder; next: slot.nextFolder; swap: slot.swap
					targetState: value.rowState; fromState: value.rowFrom; clock: value.clock; seed: value.rowSeed
					inner: value.inner
					powder: slot.made && slot.made.props ? slot.made.props.powder : 0.5
					rim: slot.made && slot.made.props ? slot.made.props.rim : 0.9
					wet: slot.made && slot.made.props ? slot.made.props.wet : 0
					bevel: slot.made && slot.made.props ? slot.made.props.bevel : 0.068
				}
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
