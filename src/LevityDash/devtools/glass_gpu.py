"""GPU liquid glass for the playground (dev only): the ground as a texture and every GPU card as one fragment shader pass.

A card's face is worked out per pixel, per frame, on the GPU, so dragging it costs a uniform change and one draw: no
rebuild, no frame of lag. The maths mirrors lib/ui/glass.py's `_liquid` (Snell or legacy pull, per-colour zoom and
reach, middle dispersion, saturate, tint, haze, side light, rim light, hairline), with two simplifications: the bevel
height and its way out come from the analytic distance field of a shape whose corner radius is at least the bevel
width (the CPU smooths the same field with three box blurs), and the frost is read from the ground's mipmaps. So it is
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

VERTEX = """#version 410 core
void main() {
    vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}
"""

GROUND = """#version 410 core
uniform sampler2D uGround;
uniform vec2 uView;      // framebuffer size, device px
out vec4 color;
void main() {
    vec2 px = vec2(gl_FragCoord.x, uView.y - gl_FragCoord.y);
    color = vec4(texture(uGround, px / uView).rgb, 1.0);
}
"""

GLASS = """#version 410 core
uniform sampler2D uGround;
uniform vec2 uView;        // framebuffer size, device px (the ground fills it)
uniform vec4 uCard;        // left, top, width, height, device px
uniform vec2 uShape;       // corner radius (device px), squircle 0/1
uniform vec4 uLens;        // depth share, bend, zoom, model (1 snell, 0 legacy)
uniform vec4 uSplit;       // dispersion, middle dispersion, saturate, blur share
uniform vec4 uTint;        // rgb, amount
uniform vec4 uLook;        // haze, shine, light x, light y
out vec4 color;

const vec3 LUMA = vec3(0.2126, 0.7152, 0.0722);

float boxDistance(vec2 f, vec2 half_, float r, float squircle) {
    vec2 q = abs(f) - half_ + r;
    vec2 m = max(q, 0.0);
    float outer = squircle > 0.5 ? sqrt(sqrt(m.x * m.x * m.x * m.x + m.y * m.y * m.y * m.y)) : length(m);
    return outer + min(max(q.x, q.y), 0.0) - r;
}

vec3 groundAt(vec2 s, float lod) {
    return textureLod(uGround, s / uView, lod).rgb;
}

// Snell through a convex squircle bevel (glass.snellProfile): landing offset in bevel widths at x (0 rim .. 1 flat).
float snell(float x) {
    float u = 1.0 - clamp(x, 0.0, 1.0);
    float u4 = u * u * u * u;
    float slope = u * u * u * pow(max(1.0 - u4, 1e-9), -0.75);
    float a = atan(slope);
    float b = asin(sin(a) / 1.5);
    return tan(a - b) * (0.3 + pow(max(1.0 - u4, 0.0), 0.25));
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
    float pull = uLens.w > 0.5 ? bend * depth * snell(x) : 1.5 * bend * depth * u * u * (1.0 + u) * (1.0 + 0.55 * into);
    float zoom = max(0.25, uLens.z);
    float dispersion = uSplit.x;
    float softLod = log2(max(1.0, uSplit.w * shortSide * 0.5 * 2.0));
    vec3 shown;
    for (int c = 0; c < 3; c++) {
        float k = 1.0 - float(c);
        float zk = zoom * (1.0 + 0.03 * uSplit.y * dispersion * k * (1.0 - into));
        float reach = pull * (1.0 + 0.08 * dispersion * k * (1.0 - into));
        vec2 s = uCard.xy + half_ + f / zk - o * reach;
        vec3 v = mix(groundAt(s, 0.0), groundAt(s, softLod), x);
        if (c == 0) shown.r = v.r; else if (c == 1) shown.g = v.g; else shown.b = v.b;
    }
    float grey = dot(shown, LUMA);
    shown = clamp(vec3(grey) + (shown - vec3(grey)) * uSplit.z, 0.0, 1.0);
    float inner = exp(min(sdf, 0.0) / (0.18 * shortSide));
    shown = mix(shown, uTint.rgb, uTint.a * ((1.0 - x) * 0.85 + x * (0.85 + 0.15 * inner)));
    vec2 light = normalize(uLook.zw);
    float side = dot(f, light) / (0.5 * length(uCard.zw));
    shown = clamp(shown * (1.0 + 0.10 * side) + 0.04 * max(side, 0.0), 0.0, 1.0);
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
        float band = exp(min(sdf, 0.0) / max(1.5, 0.014 * shortSide));
        float towards = dot(n, light);
        float facing = pow(max(towards, 0.0), 2.0) * 0.9 + pow(max(-towards, 0.0), 2.0) * 0.35 + 0.12;
        shown = mix(shown, vec3(1.0), clamp(band * facing * uLook.y, 0.0, 1.0));
        float hair = clamp(1.0 + sdf / 1.25, 0.0, 1.0) * (0.08 + 0.13 * o.y * o.y);
        shown = mix(shown, vec3(1.0), hair * uLook.y);
    }
    color = vec4(shown, cover);
}
"""


def useCoreProfile():
	"""Call before the QApplication exists: macOS only gives 4.1 core if it is asked for up front."""
	fmt = QSurfaceFormat()
	fmt.setVersion(4, 1)
	fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
	QSurfaceFormat.setDefaultFormat(fmt)


class GpuGround(QOpenGLWidget):
	"""Draws the ground, then every GPU card over it. Cards are plain objects with `geometry()`, `style`, `radius`
	and `squircle`; the widget asks `cards()` for them each frame."""

	def __init__(self, image: QImage, cards, scale):
		super().__init__()
		self.image = image
		self.cards = cards
		self.scale = scale
		self.ok = False
		self.error = ''
		self.ms = 0.0

	def initializeGL(self):
		try:
			self.vao = QOpenGLVertexArrayObject(self)
			self.vao.create()
			self.ground = self._program(GROUND)
			self.glass = self._program(GLASS)
			self.texture = QOpenGLTexture(self.image.convertToFormat(QImage.Format.Format_RGBA8888), QOpenGLTexture.MipMapGeneration.GenerateMipMaps)
			self.texture.setMinificationFilter(QOpenGLTexture.Filter.LinearMipMapLinear)
			self.texture.setMagnificationFilter(QOpenGLTexture.Filter.Linear)
			self.texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
			self.ok = True
		except Exception as error:  # a missing GL is a message on the card, not a crash
			self.error = str(error)

	def _program(self, source):
		program = QOpenGLShaderProgram(self)
		if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, VERTEX):
			raise RuntimeError(program.log())
		if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, source):
			raise RuntimeError(program.log())
		if not program.link():
			raise RuntimeError(program.log())
		return program

	def paintGL(self):
		f = self.context().functions()
		if not self.ok:
			f.glClearColor(0.3, 0, 0, 1)
			f.glClear(GL_COLOR_BUFFER_BIT)
			return
		dpr = self.devicePixelRatioF()
		vw, vh = self.width() * dpr, self.height() * dpr
		self.vao.bind()
		self.texture.bind(0)
		self.ground.bind()
		self.ground.setUniformValue1i(self.ground.uniformLocation('uGround'), 0)
		self.ground.setUniformValue(self.ground.uniformLocation('uView'), float(vw), float(vh))
		f.glDrawArrays(GL_TRIANGLES, 0, 3)
		f.glEnable(GL_BLEND)
		f.glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
		f.glEnable(GL_SCISSOR_TEST)
		p = self.glass
		p.bind()
		loc = p.uniformLocation
		p.setUniformValue1i(loc('uGround'), 0)
		p.setUniformValue(loc('uView'), float(vw), float(vh))
		for card in self.cards():
			g = card.geometry()
			s = card.style
			x, y, w, h = g.x() * dpr, g.y() * dpr, g.width() * dpr, g.height() * dpr
			f.glScissor(int(x) - 2, int(vh - y - h) - 2, int(w) + 4, int(h) + 4)
			p.setUniformValue(loc('uCard'), float(x), float(y), float(w), float(h))
			p.setUniformValue(loc('uShape'), float(card.radius * dpr), 1.0 if card.squircle else 0.0)
			p.setUniformValue(loc('uLens'), float(s.depth), float(s.bend), float(s.zoom), 1.0 if s.model == 'snell' else 0.0)
			p.setUniformValue(loc('uSplit'), float(s.dispersion), float(s.middleDispersion), float(s.saturate), float(s.blur))
			p.setUniformValue(loc('uTint'), *(float(c) for c in s.tint), float(s.tintAmount))
			lx, ly = s.light
			p.setUniformValue(loc('uLook'), float(s.haze), float(s.shine), float(lx), float(ly))
			f.glDrawArrays(GL_TRIANGLES, 0, 3)
		f.glDisable(GL_SCISSOR_TEST)
		f.glDisable(GL_BLEND)
		self.vao.release()
