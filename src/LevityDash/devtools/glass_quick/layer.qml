// The app's glass layer (lib/ui/frontends/PySide/canvas/glassquick.py): the ground picture, then one GlassEffect per glass card.
// `cardRows` and `faceRows` are list models set from Python (`_Rows`), updated in place so no delegate is rebuilt per frame.
import QtQuick
import QtQuick.Shapes
import QtQuick.Effects

Item {
	id: root
	property real skyX: 0
	property real skyY: 0
	property real skyW: 1
	property real skyH: 1
	property int skyRev: 0
	property bool curveText: true
	property bool opaque: false
	property real spinFps: 0           // 0: a turning layer turns every frame (RotationAnimator); N: in N steps a second, so the board need not render at full rate for it
	property real monoOffsetMs: 0      // Date.now() minus time.monotonic() of the app, in ms: the radar sweep's phase
	// rain and snow falling between the sky and the cards ([Sky] precipitation, lib/ui/weatherfeed.py); at amount 0 there is no such layer
	property real precipAmount: 0
	property real precipSnow: 0
	property real precipWind: 0
	property real precipDry: 0.35
	property real precipHeft: 0.5
	property real precipQuality: 1
	property color skyLight: "#ffffff"
	property real skyNight: 0
	property bool keepPanes: false   // hold every pane as a picture (GlassEffect.keep), LEVITY_GLASS_KEEP
	Behavior on precipAmount { NumberAnimation { duration: 5000 } }
	Behavior on precipDry { NumberAnimation { duration: 5000 } }
	Behavior on precipHeft { NumberAnimation { duration: 5000 } }
	Behavior on precipSnow { NumberAnimation { duration: 5000 } }
	Behavior on precipWind { NumberAnimation { duration: 5000; easing.type: Easing.InOutQuad } }
	property double spriteMs: Date.now()
	Timer { running: spriteItems.count > 0; interval: 50; repeat: true; onTriggered: root.spriteMs = Date.now() }
	property bool thermalLive: false   // a lava or stone number is on show, so its clock runs
	property bool thermalLava: false   // specifically a lava (or its hot hand-over) is on show
	property real thermalFps: 30       // while a drop falls
	property real thermalCalm: 20      // while the lava only boils
	property real thermalStoneFps: 0   // what the stone numbers need: 30 glide, 20 seams, 15 runners, 10 sparkle, 0 still
	property bool thermalLively: false
	property real thermalClock: 0
	signal thermalShown(string slot, bool there)
	signal imageStatus(string name, int status)   // the Quick board (canvas/quickboard.py) is the whole window
	Rectangle { anchors.fill: parent; color: "black"; visible: root.opaque }

	// everything a lava or ice number can have behind it, in one item, because it bends and lights what it covers
	Item {
		id: behind
		anchors.fill: parent
		Image {
			id: sky
			x: root.skyX; y: root.skyY; width: root.skyW; height: root.skyH
			source: "image://ground/" + root.skyRev
			cache: false
			fillMode: Image.Stretch
			smooth: true
			onStatusChanged: root.imageStatus("ground", status)
		}
		Precipitation {
			x: root.skyX; y: root.skyY; width: root.skyW; height: root.skyH
			amount: root.precipAmount; snow: root.precipSnow; wind: root.precipWind; dry: root.precipDry; heft: root.precipHeft
			quality: root.precipQuality; color: root.skyLight; night: root.skyNight
		}
		Repeater {
			model: cardRows
			Item {
				id: cardRow
				// a card half out of its band shows only what the band shows: lens and content are cut to the clip rect
				x: model.clipx; y: model.clipy; width: model.clipw; height: model.cliph
				clip: true
				visible: width > 0 && height > 0
				// a band step: Python hands over how far, how long and which way, and this item moves the card by itself
				// (sdx, sdy: distance in view pixels, sdur: ms, sser: changes with each step)
				property real prog: 0
				readonly property int ser: model.sser || 0
				NumberAnimation { id: slide; target: cardRow; property: "prog"; from: 0; to: 1; duration: Math.max(1, model.sdur || 1); easing.type: Easing.InOutCubic }
				onSerChanged: { slide.stop(); prog = 0; if ((model.sdur || 0) > 0) slide.start() }
				Item {
					id: cardCutBody
					anchors.fill: parent
					layer.enabled: !!model.mq
					layer.effect: MultiEffect { maskEnabled: true; maskSource: cardCutSrc }
			GlassEffect {
				x: model.cx - model.clipx + (model.sdx || 0) * cardRow.prog; y: model.cy - model.clipy + (model.sdy || 0) * cardRow.prog; width: model.cw; height: model.ch
				opacity: model.copacity
				radius: model.cr
				backdropItem: sky
				style: "liquid"
				depth: model.depth; dispersion: model.dispersion; haze: model.haze
				tint: model.tint; tintAmount: model.tintAmount
				blur: model.blur; zoom: model.zoom; shine: model.shine
				light: Qt.vector2d(model.lx, model.ly)
				color: model.color
				even: model.even
				rain: model.rain; rainScale: model.rainScale; rainQuality: model.rainQuality; rainSeed: model.rainSeed
				ice: model.ice; iceScale: model.iceScale; iceSeed: model.iceSeed
				dew: model.dew; dewFreeze: model.dewFreeze; dewSun: model.dewSun; dewScale: model.dewScale; dewSeed: model.dewSeed
				keep: root.keepPanes
			}
				}
				// the band's alpha ramp (QuickBoard.cutFields): the body is masked by a gradient picture kept beside it
				Rectangle { id: cardCutRect; visible: false; width: parent.width; height: parent.height
					gradient: Gradient { orientation: model.mv ? Gradient.Vertical : Gradient.Horizontal
						GradientStop { position: 0.0; color: "#00000000" }
						GradientStop { position: model.mp0 || 0; color: "#00000000" }
						GradientStop { position: model.mp1 || 0; color: "#ff000000" }
						GradientStop { position: model.mp2 || 0; color: "#ff000000" }
						GradientStop { position: model.mp3 || 0; color: "#00000000" }
						GradientStop { position: 1.0; color: "#00000000" }
					}
				}
				ShaderEffectSource { id: cardCutSrc; sourceItem: cardCutRect; live: true; visible: false; width: parent.width; height: parent.height }
			}
		}
		// Stage two: each card's (or band's) content, drawn here instead of on the board, so lens and content move in one frame.
		Repeater {
			model: faceRows
			Item {
				id: faceRow
				property real prog: 0
				readonly property int ser: model.sser || 0
				NumberAnimation { id: fslide; target: faceRow; property: "prog"; from: 0; to: 1; duration: Math.max(1, model.sdur || 1); easing.type: Easing.InOutCubic }
				onSerChanged: { fslide.stop(); prog = 0; if ((model.sdur || 0) > 0) fslide.start() }
				x: model.clipx; y: model.clipy; width: model.clipw; height: model.cliph
				clip: true
				opacity: model.fopacity
				visible: width > 0 && height > 0
				Item {
					id: faceCutBody
					anchors.fill: parent
					layer.enabled: !!model.mq
					layer.effect: MultiEffect { maskEnabled: true; maskSource: faceCutSrc }
					Image {
						x: model.fx - model.clipx + (model.sdx || 0) * faceRow.prog; y: model.fy - model.clipy + (model.sdy || 0) * faceRow.prog; width: model.fw; height: model.fh
						source: model.source
						cache: false
					}
				}

				Rectangle { id: faceCutRect; visible: false; width: parent.width; height: parent.height
					gradient: Gradient { orientation: model.mv ? Gradient.Vertical : Gradient.Horizontal
						GradientStop { position: 0.0; color: "#00000000" }
						GradientStop { position: model.mp0 || 0; color: "#00000000" }
						GradientStop { position: model.mp1 || 0; color: "#ff000000" }
						GradientStop { position: model.mp2 || 0; color: "#ff000000" }
						GradientStop { position: model.mp3 || 0; color: "#00000000" }
						GradientStop { position: 1.0; color: "#00000000" }
					}
				}
				ShaderEffectSource { id: faceCutSrc; sourceItem: faceCutRect; live: true; visible: false; width: parent.width; height: parent.height }
			}
		}
		// Quick board only: looping pictures baked once (the clock colon's nodules): one atlas per sprite, uploaded when its frames change, and the
		// frame shown follows the wall clock here, with nothing sent from Python between frames.
		Repeater {
			id: spriteItems
			model: spriteRows
			Item {
				readonly property int frame: Math.floor(root.spriteMs / 1000 * model.fps) % Math.max(1, model.frames)
				x: model.sx; y: model.sy; width: model.sw; height: model.sh
				clip: true
				opacity: model.sopacity
				visible: model.shown && width > 0 && height > 0
				Item {
					x: model.offs[parent.frame * 2] || 0; y: model.offs[parent.frame * 2 + 1] || 0
					width: model.cellw; height: model.cellh
					clip: true
					Image {
						x: -(parent.parent.frame % model.cols) * model.cellw; y: -Math.floor(parent.parent.frame / model.cols) * model.cellh
						width: model.cols * model.cellw; height: model.rows * model.cellh
						source: model.source
						cache: false
						smooth: true
					}
				}
			}
		}
		// Quick board only: live displays that change on their own (the radar loop) as pictures of their own, above the faces.
		Repeater {
			model: layerRows
			Item {
				x: model.clipx; y: model.clipy; width: model.clipw; height: model.cliph
				clip: true
				opacity: model.lopacity
				visible: width > 0 && height > 0
				Item {
					id: layerCutBody
					anchors.fill: parent
					layer.enabled: !!model.mq
					layer.effect: MultiEffect { maskEnabled: true; maskSource: layerCutSrc }
				Item {
					// a layer that turns about a point (the radar's sweep) is one still picture that the render thread rotates by itself
					id: turner
					property real spin: model.spin
					property real px: spin > 0 ? model.pivx : 0
					property real py: spin > 0 ? model.pivy : 0
					x: model.lx - model.clipx + px; y: model.ly - model.clipy + py; width: 0; height: 0
					RotationAnimator { id: turnAnim; target: turner; loops: Animation.Infinite; running: false; from: 0; to: 360; duration: 1000 }
					Timer {
						running: turner.spin > 0 && root.spinFps > 0; repeat: true; interval: 1000 / Math.max(1, root.spinFps)
						onTriggered: turner.rotation = ((Date.now() - root.monoOffsetMs) % turner.spin) / turner.spin * 360
					}
					function startTurn() {
						turnAnim.stop()
						if (spin > 0 && root.spinFps > 0) { turner.rotation = ((Date.now() - root.monoOffsetMs) % spin) / spin * 360 }
						else if (spin > 0) {
							var a = ((Date.now() - root.monoOffsetMs) % spin) / spin * 360
							turnAnim.duration = spin; turnAnim.from = a; turnAnim.to = a + 360
							turnAnim.start()
						} else turner.rotation = 0
					}
					onSpinChanged: startTurn()
					Component.onCompleted: startTurn()
					Image {
						x: -turner.px; y: -turner.py; width: model.lw; height: model.lh
						source: model.source
						cache: false
						smooth: true
					}
				}
				}

				Rectangle { id: layerCutRect; visible: false; width: parent.width; height: parent.height
					gradient: Gradient { orientation: model.mv ? Gradient.Vertical : Gradient.Horizontal
						GradientStop { position: 0.0; color: "#00000000" }
						GradientStop { position: model.mp0 || 0; color: "#00000000" }
						GradientStop { position: model.mp1 || 0; color: "#ff000000" }
						GradientStop { position: model.mp2 || 0; color: "#ff000000" }
						GradientStop { position: model.mp3 || 0; color: "#00000000" }
						GradientStop { position: 1.0; color: "#00000000" }
					}
				}
				ShaderEffectSource { id: layerCutSrc; sourceItem: layerCutRect; live: true; visible: false; width: parent.width; height: parent.height }
			}
		}
	}
	// Quick board only: temperature values as lava or ice (canvas/quickthermal.py). They ride a band step like the faces do.
	Timer {
		running: root.thermalLive
		repeat: true
		interval: root.thermalLava ? 1000 / (root.thermalLively ? root.thermalFps : Math.min(root.thermalFps, root.thermalCalm)) : 1000 / Math.max(4, root.thermalStoneFps)
		property double since: 0
		onRunningChanged: if (running) since = Date.now() - root.thermalClock * 1000
		onTriggered: {
			root.thermalClock = (Date.now() - since) / 1000
			var lively = false
			for (var i = 0; i < thermalItems.count; i++) lively = lively || (thermalItems.itemAt(i)?.lively ?? false)
			root.thermalLively = lively
		}
	}
	Repeater {
		id: thermalItems
		model: thermalRows
		Item {
			id: thermalRow
			property real prog: 0
			readonly property int ser: model.sser || 0
			NumberAnimation { id: tslide; target: thermalRow; property: "prog"; from: 0; to: 1; duration: Math.max(1, model.sdur || 1); easing.type: Easing.InOutCubic }
			onSerChanged: { tslide.stop(); prog = 0; if ((model.sdur || 0) > 0) tslide.start() }
			x: model.clipx; y: model.clipy; width: model.clipw; height: model.cliph
			clip: true
			opacity: model.topacity
			visible: model.shown && width > 0 && height > 0
			readonly property bool lively: visible && number.lively
			ThermalValue {
				id: number
				x: origin.x - model.clipx; y: origin.y - model.clipy; width: model.tw; height: model.th
				origin: Qt.point(model.tx + model.sdx * thermalRow.prog, model.ty + model.sdy * thermalRow.prog)
				before: Qt.rect(model.px - model.tx, model.py - model.ty, model.pw, model.ph)
				groundItem: behind
				clock: root.thermalClock
				floor: model.floor; inner: model.inner
				rowState: model.state; rowFrom: model.from; rowHot: model.hotblend; rowLava: model.lava; rowSeed: model.seed
				readonly property string folder: model.folder
				onFolderChanged: made = {look: model.look, folder: model.folder, props: model.props, hang: model.hang}
				Component.onCompleted: made = {look: model.look, folder: model.folder, props: model.props, hang: model.hang}
				onShown: there => root.thermalShown(model.id, there)
			}
		}
	}
	// Quick board only: the board's plain text as vector outlines (Shape, curve renderer), drawn by the GPU above the faces.
	Repeater {
		model: textRows
		Item {
			x: model.cx; y: model.cy; width: model.cw; height: model.ch
			clip: true
			opacity: model.alpha
			Shape {
				x: -parent.x; y: -parent.y
				preferredRendererType: root.curveText ? Shape.CurveRenderer : Shape.GeometryRenderer
				transform: Matrix4x4 { matrix: Qt.matrix4x4(model.m11, model.m21, 0, model.dx, model.m12, model.m22, 0, model.dy, 0, 0, 1, 0, 0, 0, 0, 1) }
				ShapePath {
					fillColor: model.color
					strokeWidth: -1
					fillRule: ShapePath.WindingFill
					PathSvg { path: model.svg }
				}
			}
		}
	}
	// Quick board only: what the board paints beyond the captured cards, as retained tiles above lens and faces (empty otherwise).
	Repeater {
		model: tileRows
		Image {
			x: model.tx; y: model.ty; width: model.tw; height: model.th
			source: model.source
			cache: false
			smooth: false
			onStatusChanged: root.imageStatus(model.id + " " + model.source, status)
		}
	}
}
