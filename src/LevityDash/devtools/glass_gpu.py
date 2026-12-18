"""GPU liquid glass for the playground (dev only): the ground as a texture and every GPU card as one fragment shader pass.

A card's face is worked out per pixel, per frame, on the GPU, so dragging it costs a uniform change and one draw: no
rebuild, no frame of lag. The maths mirrors lib/ui/glass.py's `_liquid` (Snell pull, per-colour zoom and
reach, middle dispersion, saturate, tint, haze, side light, rim light, hairline), with two simplifications: the bevel
height and its way out come from the analytic distance field of a shape whose corner radius is at least the bevel
width (the CPU smooths the same field with three box blurs), and the frost is read from the ground's mipmaps. A frost card has its own, shorter program (`FROST`: a mip-level gaussian blur, tint, contrast and a rim line, after `_frost` in glass.py). So it is
close to the CPU face, not identical.

OpenGL 4.1 core (macOS's newest; on a Mac Qt runs it on Metal underneath), through QOpenGLWidget.
"""
import math

import numpy as np

from PySide6.QtGui import QImage, QSurfaceFormat
from PySide6.QtOpenGL import QOpenGLShader, QOpenGLShaderProgram, QOpenGLTexture, QOpenGLVertexArrayObject
from PySide6.QtOpenGLWidgets import QOpenGLWidget

GL_TRIANGLES = 0x0004
GL_BLEND = 0x0BE2
GL_SRC_ALPHA = 0x0302
GL_ONE_MINUS_SRC_ALPHA = 0x0303
GL_SCISSOR_TEST = 0x0C11
GL_COLOR_BUFFER_BIT = 0x4000

BLUR13 = """
// 13 taps over textureLod: the centre, six on a ring at half the radius and six on the rim of the disc, the outer ring
// turned 30 degrees so the taps do not line up. `r` is the disc radius in device px; the mip level follows it, so a wide
// blur reads a coarse level (trilinear, so a fractional level is smooth) and costs the same 13 reads.
vec3 blur13(vec2 s, float r, float lod) {
    const float W0 = 3.0, W1 = 2.0, W2 = 1.0;
    vec3 sum = W0 * groundAt(s, lod);
    for (int i = 0; i < 6; i++) {
        float a = float(i) * 1.0471976;
        vec2 d = vec2(cos(a), sin(a));
        vec2 d2 = vec2(cos(a + 0.5235988), sin(a + 0.5235988));
        sum += W1 * groundAt(s + d * (0.5 * r), lod) + W2 * groundAt(s + d2 * r, lod);
    }
    return sum / (W0 + 6.0 * W1 + 6.0 * W2);
}

// decoupled luma/chroma (Rec.709): the luma takes a gentle S curve, the chroma a gain, so colours get richer without the pane getting brighter
vec3 vibrant(vec3 c, float v) {
    if (v <= 0.0) return c;
    float y = dot(c, LUMA);
    vec3 chroma = c - vec3(y);
    float y2 = mix(y, smoothstep(0.0, 1.0, y), 0.5 * v);
    return clamp(vec3(y2) + chroma * (1.0 + 1.2 * v), 0.0, 1.0);
}
"""

VERTEX = """#version 410 core
void main() {
    vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}
"""

GROUND = """#version 410 core
uniform sampler2D uGround;
uniform vec2 uView;      // framebuffer size, device px
uniform float uFlip;     // 1: the texture is a framebuffer (stored bottom up)
out vec4 color;
void main() {
    vec2 uv = vec2(gl_FragCoord.x, uView.y - gl_FragCoord.y) / uView;
    if (uFlip > 0.5) uv.y = 1.0 - uv.y;
    color = vec4(texture(uGround, uv).rgb, 1.0);
}
"""

GLASS = """#version 410 core
uniform sampler2D uGround;
uniform vec2 uView;        // framebuffer size, device px (the ground fills it)
uniform vec4 uCard;        // left, top, width, height, device px
uniform vec2 uShape;       // corner radius (device px), squircle 0/1
uniform vec4 uLens;        // depth share, bend, zoom, unused
uniform vec4 uSplit;       // dispersion, middle dispersion, saturate, blur share
uniform vec4 uTint;        // rgb, amount
uniform vec4 uLook;        // haze, shine, light x, light y
uniform vec4 uExtra;       // blur-rim, blur-falloff, vibrancy, edge-bleed
uniform vec4 uFill;        // fill rim colour rgb, amount
uniform float uFlip;       // 1: the ground is a framebuffer (stored bottom up)
uniform float uSnell[257]; // the card's edge table
out vec4 color;


float boxDistance(vec2 f, vec2 half_, float r, float squircle) {
    vec2 q = abs(f) - half_ + r;
    vec2 m = max(q, 0.0);
    float outer = squircle > 0.5 ? sqrt(sqrt(m.x * m.x * m.x * m.x + m.y * m.y * m.y * m.y)) : length(m);
    return outer + min(max(q.x, q.y), 0.0) - r;
}

vec3 groundAt(vec2 s, float lod) {
    vec2 uv = s / uView;
    if (uFlip > 0.5) uv.y = 1.0 - uv.y;
    return textureLod(uGround, uv, lod).rgb;
}
const vec3 LUMA = vec3(0.2126, 0.7152, 0.0722);
//@blur13

// Snell through the bevel (glass.snellProfile, per card: glass.edgeTable): landing offset in bevel widths at x (0 rim .. 1 flat).
float snell(float x) {
    float t = clamp(x, 0.0, 1.0) * 256.0;
    int i = min(int(t), 255);
    return mix(uSnell[i], uSnell[i + 1], t - float(i));
}

void main() {
    vec2 px = vec2(gl_FragCoord.x, uView.y - gl_FragCoord.y);
    vec2 half_ = uCard.zw * 0.5;
    vec2 f = px - uCard.xy - half_;
    float shortSide = min(uCard.z, uCard.w);
    float rad = min(uShape.x, shortSide * 0.5);
    float sharpRad = uShape.y > 0.5 ? min(rad * 1.25, shortSide * 0.5) : rad;
    float sdf = boxDistance(f, half_, sharpRad, uShape.y);
    float cover = clamp(0.5 - sdf, 0.0, 1.0);
    if (cover <= 0.0) discard;
    // The squircle's norm is not a distance (its gradient is 0.84 long on the diagonal), so the rim bands, which
    // are written in px from the edge, grow in the corners. Dividing by the gradient's length makes them even.
    float sdfN = sdf;
    if (uShape.y > 0.5) {
        vec2 gs = vec2(boxDistance(f + vec2(1.0, 0.0), half_, sharpRad, 1.0) - boxDistance(f - vec2(1.0, 0.0), half_, sharpRad, 1.0),
                       boxDistance(f + vec2(0.0, 1.0), half_, sharpRad, 1.0) - boxDistance(f - vec2(0.0, 1.0), half_, sharpRad, 1.0));
        sdfN = sdf / max(0.5 * length(gs), 0.5);
    }

    float depth = max(2.0, uLens.x * shortSide);
    // The bevel reads a shape whose corners are at least as round as it is wide, so its contours never crease.
    float turn = min(max(rad, depth), shortSide * 0.5);
    float e = 1.0;
    float d0 = boxDistance(f, half_, turn, uShape.y);
    vec2 grad = vec2(boxDistance(f + vec2(e, 0.0), half_, turn, uShape.y) - boxDistance(f - vec2(e, 0.0), half_, turn, uShape.y),
                     boxDistance(f + vec2(0.0, e), half_, turn, uShape.y) - boxDistance(f - vec2(0.0, e), half_, turn, uShape.y));
    vec2 o = grad / max(length(grad), 1e-6);           // the way out through the rim
    float x = smoothstep(0.0, 1.0, clamp(-d0 / depth, 0.0, 1.0)) * 0.15 + clamp(-d0 / depth, 0.0, 1.0) * 0.85;
    vec2 q = abs(f) - half_ + turn;
    float into = smoothstep(0.0, 0.5 * turn, min(q.x, q.y));

    float bend = min(uLens.y, 1.0);
    float u = 1.0 - x;
    float pull = bend * depth * snell(x);
    float zoom = max(0.25, uLens.z);
    float dispersion = uSplit.x;
    // blur: the base amount, plus `blur-rim` more toward the rim (the soft sample is then mixed in there too)
    float rimW = exp(min(sdfN, 0.0) / max(1.0, uExtra.y * shortSide));
    float blurW = max(1.0, uSplit.w * shortSide + uExtra.x * 0.05 * shortSide * rimW);
    float softLod = max(0.0, log2(blurW) - 1.0);
    float softMix = mix(x, 1.0, min(uExtra.x, 1.0) * rimW);
    vec3 shown;
    for (int c = 0; c < 3; c++) {
        float k = 1.0 - float(c);
        float zk = zoom * (1.0 + 0.03 * uSplit.y * dispersion * k * (1.0 - into));
        float reach = pull * (1.0 + 0.08 * dispersion * k * (1.0 - into));
        vec2 s = uCard.xy + half_ + f / zk - o * reach;
        vec3 v = mix(groundAt(s, 0.0), blur13(s, 0.5 * blurW, softLod), softMix);
        v = vibrant(v, uExtra.z);
        if (c == 0) shown.r = v.r; else if (c == 1) shown.g = v.g; else shown.b = v.b;
    }
    float grey = dot(shown, LUMA);
    shown = clamp(vec3(grey) + (shown - vec3(grey)) * uSplit.z, 0.0, 1.0);
    float inner = exp(min(sdfN, 0.0) / (0.18 * shortSide));
    shown = mix(shown, uTint.rgb, uTint.a * ((1.0 - x) * 0.85 + x * (0.85 + 0.15 * inner)));
    vec2 light = normalize(uLook.zw);
    float side = dot(f, light) / (0.5 * length(uCard.zw));
    shown = clamp(shown * (1.0 + 0.10 * side) + 0.04 * max(side, 0.0), 0.0, 1.0);
    if (uExtra.w > 0.0) {
        // edge bleed: the backdrop just outside the pane (not bent) seeps into the rim
        float out_ = 0.03 * shortSide + 3.0;
        vec3 beyond = blur13(px + o * (out_ - d0), 0.5 * out_, max(0.0, log2(out_) - 1.0));
        shown = mix(shown, vibrant(beyond, uExtra.z), clamp(uExtra.w * 0.75 * exp(min(sdfN, 0.0) / max(2.0, 0.05 * shortSide)), 0.0, 1.0));
    }
    if (uLook.x > 0.0) {
        float top = clamp(0.5 - f.y / uCard.w, 0.0, 1.0);
        shown = mix(shown, vec3(0.62), uLook.x * (0.16 * x * x + 0.10 * top * x));
    }
    if (uLook.y > 0.0) {
        vec2 rr = abs(f) - half_ + rad;
        vec2 n;
        if (rr.x > 0.0 && rr.y > 0.0) n = sign(f) * rr / max(length(rr), 1e-4);
        else if (rr.x > rr.y) n = vec2(sign(f.x), 0.0);
        else n = vec2(0.0, sign(f.y));
        float band = exp(min(sdfN, 0.0) / max(1.5, 0.014 * shortSide));
        float towards = dot(n, light);
        float facing = pow(max(towards, 0.0), 2.0) * 0.9 + pow(max(-towards, 0.0), 2.0) * 0.35 + 0.12;
        shown = mix(shown, vec3(1.0), clamp(band * facing * uLook.y, 0.0, 1.0));
        if (uFill.a > 0.0) {
            // the fill: the sky's light, softer and wider, on the sides the key does not reach
            float bandF = exp(min(sdfN, 0.0) / max(3.0, 0.045 * shortSide));
            float away = 0.3 + 0.7 * max(-towards, 0.0);
            shown = mix(shown, mix(uFill.rgb, vec3(1.0), 0.3), clamp(bandF * away * uLook.y * uFill.a * 0.45, 0.0, 1.0));
        }
        float hair = clamp(1.0 + sdfN / 1.25, 0.0, 1.0) * (0.08 + 0.13 * o.y * o.y);
        shown = mix(shown, vec3(1.0), hair * uLook.y);
    }
    color = vec4(shown, cover);
}
"""


FROST = """#version 410 core
uniform sampler2D uGround;
uniform vec2 uView;        // framebuffer size, device px
uniform vec4 uCard;        // left, top, width, height, device px
uniform vec2 uShape;       // corner radius (device px), squircle 0/1
uniform vec4 uTint;        // rgb, amount
uniform vec4 uFrost;       // blur share of the short side, shine, unused, unused
uniform vec4 uExtra;       // blur-rim, blur-falloff, vibrancy, unused
uniform float uFlip;       // 1: the ground is a framebuffer (stored bottom up)
out vec4 color;

float boxDistance(vec2 f, vec2 half_, float r, float squircle) {
    vec2 q = abs(f) - half_ + r;
    vec2 m = max(q, 0.0);
    float outer = squircle > 0.5 ? sqrt(sqrt(m.x * m.x * m.x * m.x + m.y * m.y * m.y * m.y)) : length(m);
    return outer + min(max(q.x, q.y), 0.0) - r;
}

vec3 groundAt(vec2 s, float lod) {
    vec2 uv = s / uView;
    if (uFlip > 0.5) uv.y = 1.0 - uv.y;
    return textureLod(uGround, uv, lod).rgb;
}
const vec3 LUMA = vec3(0.2126, 0.7152, 0.0722);
//@blur13

// lib/ui/glass.py's frost: the ground blurred (a box of radius blur * short side), mixed with the tint, a little more
// contrast, then a bright line hugging the rim that is strongest at the top. The blur is a 3x3 gaussian of taps over a
// mip level of about half the box width, so it is smooth and costs nine reads.
void main() {
    vec2 px = vec2(gl_FragCoord.x, uView.y - gl_FragCoord.y);
    vec2 half_ = uCard.zw * 0.5;
    vec2 f = px - uCard.xy - half_;
    float shortSide = min(uCard.z, uCard.w);
    float rad = min(uShape.x, shortSide * 0.5);
    float sharpRad = uShape.y > 0.5 ? min(rad * 1.25, shortSide * 0.5) : rad;
    float sdf = boxDistance(f, half_, sharpRad, uShape.y);
    float cover = clamp(0.5 - sdf, 0.0, 1.0);
    if (cover <= 0.0) discard;

    float rimW = exp(min(sdf, 0.0) / max(1.0, uExtra.y * shortSide));
    float width = max(1.0, 2.0 * uFrost.x * shortSide + 1.0 + uExtra.x * 0.1 * shortSide * rimW);   // the CPU box blur's width, wider toward the rim with blur-rim
    float lod = max(0.0, log2(width) - 2.0);
    vec3 blurred = vibrant(blur13(px, width * 0.35, lod), uExtra.z);
    vec3 outc = mix(blurred, uTint.rgb, uTint.a);
    outc = 1.12 * (outc - 0.5) + 0.53;
    float inside = -min(sdf, 0.0);
    float rim = exp(-inside / (0.008 * shortSide));
    float top = clamp(0.5 - f.y / uCard.w, 0.0, 1.0);
    outc += rim * (0.18 + 0.30 * top) * uFrost.y;
    color = vec4(clamp(outc, 0.0, 1.0), cover);
}
"""


IMAGE = """#version 410 core
uniform sampler2D uImage;
uniform vec2 uView;
uniform vec4 uRect;        // left, top, width, height, device px
out vec4 color;
void main() {
    vec2 px = vec2(gl_FragCoord.x, uView.y - gl_FragCoord.y);
    vec2 uv = (px - uRect.xy) / uRect.zw;
    if (any(lessThan(uv, vec2(0.0))) || any(greaterThan(uv, vec2(1.0)))) discard;
    color = texture(uImage, uv);
}
"""


def useCoreProfile():
	"""Call before the QApplication exists: macOS only gives 4.1 core if it is asked for up front."""
	fmt = QSurfaceFormat()
	fmt.setVersion(4, 1)
	fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
	QSurfaceFormat.setDefaultFormat(fmt)


GL_TEXTURE_2D = 0x0DE1
GL_TEXTURE_MIN_FILTER = 0x2801
GL_LINEAR_MIPMAP_LINEAR = 0x2703
GL_TEXTURE0 = 0x84C0


_glass = None


def _edgeTable(edge):
	"""glass.edgeTable, with glass.py loaded by path as `glass_checker` does (importing the LevityDash package would build the app's config)."""
	global _glass
	if _glass is None:
		import glass_checker
		_glass = glass_checker.load()
	return _glass.edgeTable(edge)


class GpuGround(QOpenGLWidget):
	"""Composites the whole stage on the GPU, bottom to top: the ground, then each card in its stacking order. A CPU
	card's face is drawn as a picture; a GPU card first copies what has been drawn so far (ground and every card
	below it) and bends that, so glass refracts the glass beneath it. `items()` gives the cards bottom first; each has
	`geometry()`, and either `face` (a QImage, a CPU card) or `style`, `radius` and `squircle` (a GPU card)."""

	def __init__(self, image: QImage, items, scale):
		super().__init__()
		self.image = image
		self.items = items
		self.scale = scale
		self.ok = False
		self.error = ''
		self.faces = {}  # card -> (QImage key, QOpenGLTexture)
		import collections, time
		self._clock = time.perf_counter
		self.frames = collections.deque(maxlen=240)  # (start, paint ms, gpu cards)

	def initializeGL(self):
		try:
			self.vao = QOpenGLVertexArrayObject(self)
			self.vao.create()
			self.ground = self._program(GROUND)
			self.glass = self._program(GLASS)
			self.frost = self._program(FROST)
			self.picture = self._program(IMAGE)
			self.texture = QOpenGLTexture(self.image.convertToFormat(QImage.Format.Format_RGBA8888), QOpenGLTexture.MipMapGeneration.GenerateMipMaps)
			self.texture.setMinificationFilter(QOpenGLTexture.Filter.LinearMipMapLinear)
			self.texture.setMagnificationFilter(QOpenGLTexture.Filter.Linear)
			self.texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
			self.scene = self.copy = None
			self.ok = True
		except Exception as error:  # a missing GL is a message on the card, not a crash
			self.error = str(error)

	def _program(self, source):
		program = QOpenGLShaderProgram(self)
		if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, VERTEX):
			raise RuntimeError(program.log())
		if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, source.replace('//@blur13', BLUR13)):
			raise RuntimeError(program.log())
		if not program.link():
			raise RuntimeError(program.log())
		return program

	def _targets(self, w, h):
		from PySide6.QtCore import QSize
		from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat
		if self.scene is None or self.scene.size() != QSize(w, h):
			fmt = QOpenGLFramebufferObjectFormat()
			fmt.setInternalTextureFormat(0x8058)  # GL_RGBA8
			fmt.setMipmap(True)
			self.scene = QOpenGLFramebufferObject(QSize(w, h), fmt)
			self.copy = QOpenGLFramebufferObject(QSize(w, h), fmt)

	def _face(self, card):
		image = card.face
		key = image.cacheKey()
		hit = self.faces.get(card)
		if hit is None or hit[0] != key:
			if hit is not None:
				hit[1].destroy()
			texture = QOpenGLTexture(image.convertToFormat(QImage.Format.Format_RGBA8888), QOpenGLTexture.MipMapGeneration.DontGenerateMipMaps)
			texture.setMinificationFilter(QOpenGLTexture.Filter.Linear)
			texture.setMagnificationFilter(QOpenGLTexture.Filter.Linear)
			texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
			hit = (key, texture)
			self.faces[card] = hit
		return hit[1]

	def paintGL(self):
		start = self._clock()
		self._paint()
		self.context().functions().glFlush()
		self.frames.append((start, (self._clock() - start) * 1000, sum(1 for c in self.items() if hasattr(c, 'gl'))))
		if self.continuous:
			self.update()

	continuous = False

	def _paint(self):
		f = self.context().functions()
		if not self.ok:
			f.glClearColor(0.3, 0, 0, 1)
			f.glClear(GL_COLOR_BUFFER_BIT)
			return
		from PySide6.QtCore import QRect
		from PySide6.QtOpenGL import QOpenGLFramebufferObject
		dpr = self.devicePixelRatioF()
		vw, vh = int(round(self.width() * dpr)), int(round(self.height() * dpr))
		self._targets(vw, vh)
		whole = QRect(0, 0, vw, vh)
		self.vao.bind()
		f.glViewport(0, 0, vw, vh)
		# the ground into the scene
		self.scene.bind()
		self.texture.bind(0)
		g = self.ground
		g.bind()
		g.setUniformValue1i(g.uniformLocation('uGround'), 0)
		g.setUniformValue(g.uniformLocation('uView'), float(vw), float(vh))
		g.setUniformValue1f(g.uniformLocation('uFlip'), 0.0)
		f.glDrawArrays(GL_TRIANGLES, 0, 3)
		f.glEnable(GL_SCISSOR_TEST)
		for card in self.items():
			r = card.geometry()
			x, y, w, h = r.x() * dpr, r.y() * dpr, r.width() * dpr, r.height() * dpr
			f.glScissor(int(x) - 2, int(vh - y - h) - 2, int(w) + 4, int(h) + 4)
			if getattr(card, 'face', None) is not None and not hasattr(card, 'gl'):
				texture = self._face(card)
				texture.bind(0)
				p = self.picture
				p.bind()
				p.setUniformValue1i(p.uniformLocation('uImage'), 0)
				p.setUniformValue(p.uniformLocation('uView'), float(vw), float(vh))
				p.setUniformValue(p.uniformLocation('uRect'), float(x), float(y), float(w), float(h))
				f.glEnable(GL_BLEND)
				f.glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
				f.glDrawArrays(GL_TRIANGLES, 0, 3)
				f.glDisable(GL_BLEND)
			elif hasattr(card, 'style') and hasattr(card, 'gl'):
				# what is under this card now: the scene so far, copied, with mipmaps for its frost
				f.glDisable(GL_SCISSOR_TEST)
				QOpenGLFramebufferObject.blitFramebuffer(self.copy, whole, self.scene, whole)
				self.scene.bind()
				f.glActiveTexture(GL_TEXTURE0)
				f.glBindTexture(GL_TEXTURE_2D, self.copy.texture())
				f.glGenerateMipmap(GL_TEXTURE_2D)
				f.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR_MIPMAP_LINEAR)
				f.glEnable(GL_SCISSOR_TEST)
				self._glass(f, card, x, y, w, h, dpr, vw, vh)
		f.glDisable(GL_SCISSOR_TEST)
		# the scene to the screen
		self.scene.release()
		QOpenGLFramebufferObject.bindDefault()
		f.glBindFramebuffer(0x8D40, self.defaultFramebufferObject())
		f.glActiveTexture(GL_TEXTURE0)
		f.glBindTexture(GL_TEXTURE_2D, self.scene.texture())
		g.bind()
		g.setUniformValue1i(g.uniformLocation('uGround'), 0)
		g.setUniformValue(g.uniformLocation('uView'), float(vw), float(vh))
		g.setUniformValue1f(g.uniformLocation('uFlip'), 1.0)
		f.glDrawArrays(GL_TRIANGLES, 0, 3)
		self.vao.release()

	def _frost(self, f, card, x, y, w, h, dpr, vw, vh):
		"""A frost card: the same shape as liquid, no bevel (`FROST`)."""
		p = self.frost
		p.bind()
		loc = p.uniformLocation
		s = card.style
		p.setUniformValue1i(loc('uGround'), 0)
		p.setUniformValue(loc('uView'), float(vw), float(vh))
		p.setUniformValue1f(loc('uFlip'), 1.0)
		p.setUniformValue(loc('uCard'), float(x), float(y), float(w), float(h))
		p.setUniformValue(loc('uShape'), float(card.radius * dpr), 1.0 if card.squircle else 0.0)
		p.setUniformValue(loc('uTint'), *(float(c) for c in s.tint), float(s.tintAmount))
		p.setUniformValue(loc('uFrost'), float(s.blur), float(s.shine), 0.0, 0.0)
		p.setUniformValue(loc('uExtra'), float(s.blurRim), float(s.blurFalloff), float(s.vibrancy), 0.0)
		f.glEnable(GL_BLEND)
		f.glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
		f.glDrawArrays(GL_TRIANGLES, 0, 3)
		f.glDisable(GL_BLEND)

	def _glass(self, f, card, x, y, w, h, dpr, vw, vh):
		if card.style.style == 'frost':
			return self._frost(f, card, x, y, w, h, dpr, vw, vh)
		p = self.glass
		p.bind()
		loc = p.uniformLocation
		s = card.style
		p.setUniformValue1i(loc('uGround'), 0)
		p.setUniformValue(loc('uView'), float(vw), float(vh))
		p.setUniformValue1f(loc('uFlip'), 1.0)
		p.setUniformValue(loc('uCard'), float(x), float(y), float(w), float(h))
		p.setUniformValue(loc('uShape'), float(card.radius * dpr), 1.0 if card.squircle else 0.0)
		p.setUniformValue(loc('uLens'), float(s.depth), float(s.bend), float(s.zoom), 0.0)
		p.setUniformValue(loc('uSplit'), float(s.dispersion), float(s.middleDispersion), float(s.saturate), float(s.blur))
		p.setUniformValue(loc('uTint'), *(float(c) for c in s.tint), float(s.tintAmount))
		lx, ly = s.light
		p.setUniformValue(loc('uLook'), float(s.haze), float(s.shine), float(lx), float(ly))
		p.setUniformValue(loc('uExtra'), float(s.blurRim), float(s.blurFalloff), float(s.vibrancy), float(s.edgeBleed))
		p.setUniformValue(loc('uFill'), *(float(c) for c in s.color), float(s.fill))
		table = np.ascontiguousarray(_edgeTable(s.edge), dtype=np.float32)
		p.setUniformValueArray(loc('uSnell'), table, len(table), 1)
		f.glEnable(GL_BLEND)
		f.glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
		f.glDrawArrays(GL_TRIANGLES, 0, 3)
		f.glDisable(GL_BLEND)
