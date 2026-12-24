"""The goo text effect's `field` model on the GPU: every per-pixel step as a fragment shader pass, offscreen.

The CPU path (texteffect.py `_gooField`, `_gooFinish`, `_gooArrays`, `_gooPixmap`, with the C kernels in lib/native)
stays the reference and the fallback. Here the same picture is made in one OpenGL 4.1 core context of our own, on an
offscreen surface, and read back as an 8-bit premultiplied image: no QOpenGLWidget, nothing synchronised with the
window's repaint (that is what stalled the GPU sky on the wall display).

What stays on the CPU: drawing the letters into a mask (QPainter) and finding the eroded core's connected parts
(scipy `label`), because labelling is not a per-pixel job. Everything else runs here:

- distance fields by jump flooding (1+JFA): to the core, to the rest, to each part (only in its box plus its reach),
  and into the finished blob for the dome. JFA is exact for almost every pixel and off by a fraction of a pixel on
  a few, so the picture matches the CPU's to within a level or two at the edge;
- the exponential smooth minimum of the parts, the `round` gaussian, grow, open;
- the finish blur and cut, the last `smooth`;
- the dome's height, its gaussian, the normals and the light (diffuse, dark tone, gloss, rim);
- the shadow: shifted blob, three box blurs each way;
- compose (premultiplied) and the supersample average, straight into an 8-bit target.

Looks this does not cover (the `ramp` model, wobble, float/hover, a lava `core`, the flat bevel's strips) answer None
from `render`, and the caller makes them on the CPU as before. Only the GUI thread may use it (`render` checks).
`LEVITY_GOO_GPU=0` turns it off; `enable()` turns it on for this process (the lab does).
"""
from __future__ import annotations

import math
import os
import time
from typing import Optional

import numpy as np

__all__ = ['enable', 'enabled', 'available', 'eligible', 'render', 'lastTimings']

_on = os.environ.get('LEVITY_GOO_GPU', '').lower() in ('1', 'true', 'on', 'yes')
_off = os.environ.get('LEVITY_GOO_GPU', '').lower() in ('0', 'false', 'off', 'no')
_engine = None
_failed = False
lastTimings: dict = {}

GL_TRIANGLES = 0x0004
GL_TEXTURE_2D = 0x0DE1
GL_TEXTURE0 = 0x84C0
GL_TEXTURE_MIN_FILTER = 0x2801
GL_TEXTURE_MAG_FILTER = 0x2800
GL_NEAREST = 0x2600
GL_LINEAR = 0x2601
GL_TEXTURE_WRAP_S = 0x2802
GL_TEXTURE_WRAP_T = 0x2803
GL_CLAMP_TO_EDGE = 0x812F
GL_SCISSOR_TEST = 0x0C11
GL_RGBA = 0x1908
GL_UNSIGNED_BYTE = 0x1401
GL_FLOAT = 0x1406
GL_RGBA32F = 0x8814
GL_RGBA8 = 0x8058


def enable(on: bool = True) -> None:
	"""Use the GPU for this process (unless `LEVITY_GOO_GPU=0`)."""
	global _on
	_on = on


def enabled() -> bool:
	return _on and not _off and not _failed


def usable() -> bool:
	"""Whether a look this module can make would go to the GPU, without making the engine (the wgpu one is made by the
	first worker that renders): on, not failed, and a backend that works off the GUI thread or is already up."""
	if not enabled():
		return False
	return backend() == 'wgpu' or _engine is not None


VERTEX = """#version 410 core
void main() {
    vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}
"""

HEAD = """#version 410 core
out vec4 color;
ivec2 P() { return ivec2(gl_FragCoord.xy); }
"""

# Seeds for a distance field: a pixel is a seed (its own position) when its value passes the test, else -1.
# uMatch 1: the value equals uTarget (a part id); 0: the value is above 0.5. uInvert flips the test.
SEED = HEAD + """
uniform sampler2D uSrc;
uniform int uMatch;
uniform float uTarget;
uniform int uInvert;
void main() {
    float v = texelFetch(uSrc, P(), 0).r;
    bool hit = uMatch == 1 ? abs(v - uTarget) < 0.5 : v > 0.5;
    if (uInvert == 1) hit = !hit;
    color = hit ? vec4(vec2(P()), 0.0, 0.0) : vec4(-1.0);
}
"""

# One jump-flooding step: keep the nearest seed among this pixel's and its eight neighbours' at `uStep`.
JFA = HEAD + """
uniform sampler2D uSeed;
uniform int uStep;
uniform ivec4 uRect;   // x0 y0 x1 y1 (exclusive): only seeds read inside it
void main() {
    ivec2 p = P();
    vec2 best = vec2(-1.0);
    float bestD = 1e30;
    for (int dy = -1; dy <= 1; dy++)
        for (int dx = -1; dx <= 1; dx++) {
            ivec2 q = p + ivec2(dx, dy) * uStep;
            if (q.x < uRect.x || q.y < uRect.y || q.x >= uRect.z || q.y >= uRect.w) continue;
            vec2 s = texelFetch(uSeed, q, 0).xy;
            if (s.x < 0.0) continue;
            vec2 d = s - vec2(p);
            float dd = dot(d, d);
            if (dd < bestD) { bestD = dd; best = s; }
        }
    color = vec4(best, 0.0, 0.0);
}
"""

DIST = """
float seedDist(sampler2D seeds, ivec2 p) {
    vec2 s = texelFetch(seeds, p, 0).xy;
    return s.x < 0.0 ? 1e4 : length(s - vec2(p));   // no seed in reach: far (bigger than any picture)
}
"""

# The signed distance to a mask's edge, between pixel centres: 0.5 - (distance to the outside) inside,
# (distance to the inside) - 0.5 outside. `_signed` in texteffect.py.
SIGNED = HEAD + DIST + """
uniform sampler2D uMask;     // r > 0.5 inside (uMatch 0), or r != 0 inside (uMatch 1)
uniform int uMatch;
uniform sampler2D uToIn;     // seeds: the inside
uniform sampler2D uToOut;    // seeds: the outside
void main() {
    ivec2 p = P();
    float v = texelFetch(uMask, p, 0).r;
    bool inside = uMatch == 1 ? v > 0.5 : v > 0.5;
    float d = inside ? 0.5 - seedDist(uToOut, p) : seedDist(uToIn, p) - 0.5;
    color = vec4(d, 0.0, 0.0, 0.0);
}
"""

# One part's pull added to the running total (ping-pong, inside the part's box plus its reach).
ACCUM = HEAD + DIST + """
uniform sampler2D uTotal;
uniform sampler2D uNearest;
uniform sampler2D uParts;
uniform sampler2D uSeed;   // seeds: this part
uniform float uTarget;
uniform float uK;
void main() {
    ivec2 p = P();
    float total = texelFetch(uTotal, p, 0).r;
    float nearest = texelFetch(uNearest, p, 0).r;
    float id = texelFetch(uParts, p, 0).r;
    float term;
    if (abs(id - uTarget) < 0.5) term = 1.0;   // inside the part: its own distance is the nearest
    else {
        float d = seedDist(uSeed, p) - 0.5;
        term = exp(-clamp(d - nearest, 0.0, 40.0 * uK) / uK);
    }
    color = vec4(total + term, 0.0, 0.0, 0.0);
}
"""

SDF = HEAD + """
uniform sampler2D uNearest;
uniform sampler2D uTotal;
uniform float uK;
void main() {
    ivec2 p = P();
    float t = texelFetch(uTotal, p, 0).r;
    color = vec4(texelFetch(uNearest, p, 0).r - uK * log(max(t, 1.0)), 0.0, 0.0, 0.0);
}
"""

# A symmetric 1D kernel (taps in a texture, 2r+1 of them) along x or y. uMode 0: mirrored at the edge like scipy's
# 'reflect'; 1: zero outside. All four channels.
MAXTAPS = 511   # a gaussian of sigma 63 px; macOS guarantees 1024 fragment uniform components

CONV = HEAD.replace('out vec4 color;', f'out vec4 color;\n#define MAXTAPS {MAXTAPS}') + """
uniform sampler2D uSrc;
uniform float uKernel[MAXTAPS];
uniform int uR;
uniform int uAxis;
uniform int uMode;
uniform ivec2 uSize;
int mirror(int i, int n) {
    if (n == 1) return 0;
    int period = 2 * n;
    i = i % period;
    if (i < 0) i += period;
    return i < n ? i : period - 1 - i;
}
void main() {
    ivec2 p = P();
    vec4 acc = vec4(0.0);
    int n = uAxis == 0 ? uSize.x : uSize.y;
    for (int j = -uR; j <= uR; j++) {
        ivec2 q = p;
        int c = (uAxis == 0 ? p.x : p.y) + j;
        if (c < 0 || c >= n) {
            if (uMode == 1) continue;
            c = mirror(c, n);
        }
        if (uAxis == 0) q.x = c; else q.y = c;
        acc += uKernel[j + uR] * texelFetch(uSrc, q, 0);
    }
    color = acc;
}
"""

# The field grown out (blob) and the eroded core grown back (opened), from the rounded field: (blob, opened).
BLOB = HEAD + """
uniform sampler2D uSdf;
uniform float uErode;
uniform float uGrow;
void main() {
    float sdf = texelFetch(uSdf, P(), 0).r;
    float opened = clamp(0.5 - (sdf - uErode), 0.0, 1.0);
    float blob = clamp(0.5 - (sdf - uGrow), 0.0, 1.0);
    color = vec4(max(blob, opened), opened, 0.0, 0.0);
}
"""

# The finish: the softened blob cut (uCut 1: (v - low) / range) or kept (0), never under the core. (blob, core).
FINISH = HEAD + """
uniform sampler2D uSoft;
uniform sampler2D uBlob;
uniform int uCut;
uniform float uLow;
uniform float uRange;
void main() {
    ivec2 p = P();
    float v = texelFetch(uSoft, p, 0).r;
    float core = texelFetch(uBlob, p, 0).g;
    if (uCut == 1) v = clamp((v - uLow) / uRange, 0.0, 1.0);
    color = vec4(max(v, core), core, 0.0, 0.0);
}
"""

# The dome's height from each pixel's depth into the blob (`_gooNormals` / goo_dome).
DOME = HEAD + DIST + """
uniform sampler2D uBlob;
uniform sampler2D uToOut;   // seeds: blob <= 0.5
uniform float uDome;
uniform float uRelief;
void main() {
    ivec2 p = P();
    float b = texelFetch(uBlob, p, 0).r;
    float inside = (b > 0.5 ? seedDist(uToOut, p) : 0.0) + clamp(b - 0.5, -0.5, 0.5);
    float u = clamp(inside / uDome, 0.0, 1.0);
    float v = 1.0 - u;
    color = vec4(uRelief * uDome * sqrt(clamp(1.0 - v * v, 0.0, 1.0)), 0.0, 0.0, 0.0);
}
"""

# The shadow's strength before its blur, at the picture's own size: the blob moved by uShift (source pixels) and
# averaged over each uSS x uSS block. The shadow is far softer than a block, so it is blurred at this size.
DOWN = HEAD + """
uniform sampler2D uBlob;
uniform ivec2 uShift;
uniform ivec2 uSize;
uniform int uSS;
void main() {
    float acc = 0.0;
    for (int dy = 0; dy < uSS; dy++)
        for (int dx = 0; dx < uSS; dx++) {
            ivec2 q = P() * uSS + ivec2(dx, dy) - uShift;
            if (q.x >= 0 && q.y >= 0 && q.x < uSize.x && q.y < uSize.y) acc += texelFetch(uBlob, q, 0).r;
        }
    color = vec4(acc / float(uSS * uSS), 0.0, 0.0, 0.0);
}
"""

# The three blurred layers of a cast shadow (lib/shadowstack.py) laid over each other, each as dark as its weight.
STACK = HEAD + """
uniform sampler2D uNear;
uniform sampler2D uMiddle;
uniform sampler2D uFar;
uniform vec3 uWeights;
void main() {
    ivec2 p = P();
    vec3 cast = vec3(texelFetch(uNear, p, 0).r, texelFetch(uMiddle, p, 0).r, texelFetch(uFar, p, 0).r);
    vec3 through = 1.0 - clamp(cast, 0.0, 1.0) * uWeights;
    color = vec4(1.0 - through.x * through.y * through.z, 0.0, 0.0, 0.0);
}
"""

# Light, compose and the supersample average, into the 8-bit picture (one output pixel per uSS x uSS source pixels).
# The lighting is goo_shade in lib/native/kernels.c, line for line; the compose is `_gooCompose`.
COMPOSE = HEAD + """
uniform sampler2D uBlob;     // r: the finished blob
uniform sampler2D uZ;        // the dome's height (uSurface 1)
uniform sampler2D uCast;     // the shadow's strength (uShadow 1), at the output size
uniform ivec2 uSize;         // source size
uniform int uSS;
uniform int uSurface;
uniform int uShadow;
uniform vec3 uInk;
uniform vec4 uLight;         // lx ly lz amount
uniform vec4 uLook;          // darkAmount gloss shine rim
uniform float uMix;          // LIGHT_TINT
uniform vec3 uTone;
uniform vec3 uTint;
uniform vec3 uShadowColour;
uniform float uCastScale;
uniform float uAlpha;
float z(ivec2 q) { return texelFetch(uZ, q, 0).r; }
vec3 lit(ivec2 q) {
    if (uSurface == 0) return uInk;
    float gx, gy;
    if (uSize.x < 2) gx = 0.0; else if (q.x == 0) gx = z(q + ivec2(1, 0)) - z(q);
    else if (q.x == uSize.x - 1) gx = z(q) - z(q - ivec2(1, 0)); else gx = (z(q + ivec2(1, 0)) - z(q - ivec2(1, 0))) * 0.5;
    if (uSize.y < 2) gy = 0.0; else if (q.y == 0) gy = z(q + ivec2(0, 1)) - z(q);
    else if (q.y == uSize.y - 1) gy = z(q) - z(q - ivec2(0, 1)); else gy = (z(q + ivec2(0, 1)) - z(q - ivec2(0, 1))) * 0.5;
    float norm = sqrt(gx * gx + gy * gy + 1.0);
    vec3 n = vec3(-gx / norm, -gy / norm, 1.0 / norm);
    vec3 L = uLight.xyz;
    float shade = dot(n, L) - L.z;
    float litv = clamp(shade / max(1e-3, 1.0 - L.z), 0.0, 1.0) * uLight.w;
    float dark = clamp(-shade / (L.z + 0.35), 0.0, 1.0) * uLook.x;
    vec3 keep = 1.0 - uMix + uMix * uTint;
    vec3 v = uInk * keep;
    v = v + (uTint - v) * (0.6 * litv);
    v = v + (uTone - v) * (0.85 * dark);
    if (uLook.y > 0.0) {
        vec3 h = vec3(L.x, L.y, L.z + 1.0);
        float nh = clamp(dot(n, h) / length(h), 0.0, 1.0);
        float power = 4.0 + 300.0 * uLook.z * uLook.z;
        float spec = nh > 0.0 ? clamp(uLook.y * (0.5 + 0.5 * uLook.z) * pow(nh, power), 0.0, 1.0) : 0.0;
        v = v + (uTint - v) * spec;
    }
    if (uLook.w > 0.0) {
        float f = 1.0 - n.z;
        v = v + (uTint - v) * clamp(uLook.w * f * f * f, 0.0, 1.0);
    }
    return clamp(v, 0.0, 1.0);
}
void main() {
    ivec2 o = P();
    vec4 acc = vec4(0.0);
    for (int dy = 0; dy < uSS; dy++)
        for (int dx = 0; dx < uSS; dx++) {
            ivec2 q = o * uSS + ivec2(dx, dy);
            float b = texelFetch(uBlob, q, 0).r;
            float s = uShadow == 1 ? texture(uCast, (vec2(q) + 0.5) / float(uSS) / vec2(textureSize(uCast, 0))).r * uCastScale : 0.0;
            float inv = 1.0 - b;
            vec3 c = lit(q);
            acc += vec4(c * b + uShadowColour * s * inv, b + s * inv) * uAlpha;
        }
    color = clamp(acc / float(uSS * uSS), 0.0, 1.0);
}
"""


from LevityDash.lib import shadowstack
from LevityDash.lib.ui.frontends.PySide.goowgpu import TooBig as _TooBig   # one class for both engines


class _Ints(tuple):
	"""Uniform values that are an ivec2/ivec4 (a plain tuple is a float vector)."""


class _Engine:
	"""One offscreen context, its programs, and float targets by size."""

	def __init__(self):
		from PySide6.QtGui import QOffscreenSurface, QOpenGLContext, QSurfaceFormat
		from PySide6.QtOpenGL import QOpenGLShader, QOpenGLShaderProgram, QOpenGLVertexArrayObject
		fmt = QSurfaceFormat()
		fmt.setVersion(4, 1)
		fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
		self.context = QOpenGLContext()
		self.context.setFormat(fmt)
		if not self.context.create():
			raise RuntimeError('no OpenGL 4.1 context')
		self.surface = QOffscreenSurface()
		self.surface.setFormat(self.context.format())
		self.surface.create()
		self.current()
		self.gl = self.context.functions()
		self.ex = self.context.extraFunctions()
		self.vao = QOpenGLVertexArrayObject()
		self.vao.create()
		self.programs = {}
		for name, source in (('seed', SEED), ('jfa', JFA), ('signed', SIGNED), ('accum', ACCUM), ('sdf', SDF), ('conv', CONV),
		                     ('blob', BLOB), ('finish', FINISH), ('dome', DOME), ('down', DOWN), ('stack', STACK), ('compose', COMPOSE)):
			program = QOpenGLShaderProgram()
			ok = program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, VERTEX)
			ok = ok and program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, source)
			if not ok or not program.link():
				raise RuntimeError(f'goo shader {name}: {program.log()}')
			self.programs[name] = program
		self.targets: dict = {}
		self.kernels: dict = {}
		self.uploads: dict = {}
		self.outputs: dict = {}

	def current(self):
		if not self.context.makeCurrent(self.surface):
			raise RuntimeError('cannot make the goo GPU context current')

	# -- the interface `_render` shares with goowgpu.Engine --

	def begin(self):
		self.current()
		self.vao.bind()

	def end(self):
		pass

	def tex(self, fbo):
		return fbo.texture()

	def clear(self, fbo):
		fbo.bind()
		self.gl.glViewport(0, 0, fbo.width(), fbo.height())
		self.gl.glClearColor(0, 0, 0, 0)
		self.gl.glClear(0x4000)

	def copy(self, source, target):
		from PySide6.QtOpenGL import QOpenGLFramebufferObject
		target.bind()
		self.gl.glViewport(0, 0, target.width(), target.height())
		QOpenGLFramebufferObject.blitFramebuffer(target, source)

	def read(self, out):
		w, h = out.width(), out.height()
		rgba = np.empty((h, w, 4), np.uint8)
		out.bind()
		self.ex.glReadPixels(0, 0, w, h, GL_RGBA, GL_UNSIGNED_BYTE, rgba)
		out.release()
		return rgba

	# -- resources --

	def target(self, name: str, w: int, h: int):
		"""A float RGBA target (framebuffer + its texture) by name and size."""
		from PySide6.QtCore import QSize
		from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat
		key = (name, w, h)
		fbo = self.targets.get(key)
		if fbo is None:
			for old in [k for k in self.targets if k[0] == name]:
				del self.targets[old]
			fmt = QOpenGLFramebufferObjectFormat()
			fmt.setInternalTextureFormat(GL_RGBA32F)
			fbo = self.targets[key] = QOpenGLFramebufferObject(QSize(w, h), fmt)
		return fbo

	def upload(self, name: str, array: np.ndarray):
		"""A float32 H x W array as a single-channel float texture (kept by name, reallocated on a new size)."""
		from PySide6.QtOpenGL import QOpenGLTexture
		h, w = array.shape
		texture = self.uploads.get(name)
		if texture is None or (texture.width(), texture.height()) != (w, h):
			texture = QOpenGLTexture(QOpenGLTexture.Target.Target2D)
			texture.setFormat(QOpenGLTexture.TextureFormat.R32F)
			texture.setSize(w, h)
			texture.setMipLevels(1)
			texture.allocateStorage()
			texture.setMinificationFilter(QOpenGLTexture.Filter.Nearest)
			texture.setMagnificationFilter(QOpenGLTexture.Filter.Nearest)
			self.uploads[name] = texture
		texture.setData(QOpenGLTexture.PixelFormat.Red, QOpenGLTexture.PixelType.Float32, np.ascontiguousarray(array, np.float32).tobytes())
		return texture.textureId()

	def output(self, w: int, h: int):
		from PySide6.QtCore import QSize
		from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat
		fbo = self.outputs.get((w, h))
		if fbo is None:
			self.outputs.clear()
			fmt = QOpenGLFramebufferObjectFormat()
			fmt.setInternalTextureFormat(GL_RGBA8)
			fbo = self.outputs[(w, h)] = QOpenGLFramebufferObject(QSize(w, h), fmt)
		return fbo

	# -- passes --

	def run(self, program: str, fbo, textures: dict, uniforms: dict, rect=None, linear=()):
		"""Draw `program` over `fbo` (or only `rect`, x0 y0 x1 y1), with `textures` {uniform: texture id}."""
		gl = self.gl
		p = self.programs[program]
		fbo.bind()
		gl.glViewport(0, 0, fbo.width(), fbo.height())
		if rect is not None:
			gl.glEnable(GL_SCISSOR_TEST)
			gl.glScissor(rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1])
		p.bind()
		for unit, (name, texture) in enumerate(textures.items()):
			gl.glActiveTexture(GL_TEXTURE0 + unit)
			gl.glBindTexture(GL_TEXTURE_2D, texture)
			mode = GL_LINEAR if name in linear else GL_NEAREST
			gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, mode)
			gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, mode)
			gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
			gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
			p.setUniformValue1i(p.uniformLocation(name), unit)
		for name, value in uniforms.items():
			location = p.uniformLocation(name)
			if isinstance(value, _Ints):
				(gl.glUniform2i if len(value) == 2 else gl.glUniform4i)(location, *[int(v) for v in value])
			elif isinstance(value, (bool, int)):
				p.setUniformValue1i(location, int(value))
			elif isinstance(value, float):
				p.setUniformValue1f(location, value)
			else:
				p.setUniformValue(location, *[float(v) for v in value])
		gl.glDrawArrays(GL_TRIANGLES, 0, 3)
		if rect is not None:
			gl.glDisable(GL_SCISSOR_TEST)

	def distance(self, name: str, source: int, W: int, H: int, match: bool = False, target: float = 0.0, invert: bool = False,
	             rect=None, reach: Optional[float] = None):
		"""Jump-flood seeds for the pixels of `source` that pass the test; the texture of `name`'s nearest-seed map."""
		rect = rect or (0, 0, W, H)
		a, b = self.target(name, W, H), self.target(name + '~', W, H)
		self.run('seed', a, {'uSrc': source}, {'uMatch': int(match), 'uTarget': float(target), 'uInvert': int(invert)}, rect)
		span = max(rect[2] - rect[0], rect[3] - rect[1])
		if reach is not None:
			span = min(span, reach)
		step = 1 << max(0, math.ceil(math.log2(max(2.0, span))) - 1)
		steps = []
		while step >= 1:
			steps.append(step)
			step //= 2
		steps.append(1)   # 1+JFA: one more unit step mends most of the flood's few misses
		for step in steps:
			self.run('jfa', b, {'uSeed': a.texture()}, {'uStep': step, 'uRect': _Ints(rect)}, rect)
			a, b = b, a
		return a.texture()

	def conv(self, name: str, source: int, W: int, H: int, taps: np.ndarray, axis: int, mode: int):
		taps = np.asarray(taps, np.float32)
		if taps.size > MAXTAPS:
			raise _TooBig(f'{taps.size} taps')
		out = self.target(name, W, H)
		p = self.programs['conv']
		p.bind()
		p.setUniformValueArray(p.uniformLocation('uKernel'), taps.tolist(), taps.size, 1)
		self.run('conv', out, {'uSrc': source}, {'uR': (len(taps) - 1) // 2, 'uAxis': axis, 'uMode': mode, 'uSize': _Ints((W, H))})
		return out.texture()

	def gaussian(self, name: str, source: int, W: int, H: int, sigma: float, mode: int = 0):
		r = int(4.0 * sigma + 0.5)
		x = np.arange(-r, r + 1, dtype=np.float64)
		k = np.exp(-0.5 * x * x / (sigma * sigma))
		k = (k / k.sum()).astype(np.float32)
		first = self.conv(name + '-y', source, W, H, k, 1, mode)
		return self.conv(name + '-x', first, W, H, k, 0, mode)


_creating = __import__('threading').Lock()


def backend() -> str:
	"""`wgpu` (any thread, Metal on a Mac), `gl` (the GUI thread, OpenGL 4.1) or '' when there is neither."""
	want = os.environ.get('LEVITY_GOO_GPU_BACKEND', 'auto').lower()
	if want in ('gl', 'wgpu'):
		return want
	from LevityDash.lib.ui.frontends.PySide import goowgpu
	if goowgpu.available():
		return 'wgpu'
	import sys
	return '' if sys.platform == 'darwin' else 'gl'   # Apple's OpenGL is the slow compile this exists to avoid: the CPU instead


def available() -> bool:
	"""Whether the GPU path is on and has a working engine. The OpenGL engine is made on the GUI thread; wgpu's anywhere."""
	global _engine, _failed
	if not enabled():
		return False
	if _engine is not None:
		return True
	with _creating:
		if _engine is not None:
			return True
		if not backend():
			return False
		try:
			if backend() == 'wgpu':
				from LevityDash.lib.ui.frontends.PySide import goowgpu
				_engine = goowgpu.Engine()
			else:
				from PySide6.QtCore import QThread
				from PySide6.QtWidgets import QApplication
				app = QApplication.instance()
				if app is None or QThread.currentThread() is not app.thread():
					return False
				_engine = _Engine()
				app.aboutToQuit.connect(_shutdown)
		except Exception:  # noqa: BLE001 - no GPU here: the CPU makes every goo
			import logging
			logging.getLogger(__name__).warning('goo GPU engine unavailable, using the CPU', exc_info=True)
			_failed = True
			return False
	return True


def _shutdown() -> None:
	"""Free the GPU objects while their context is still current (Qt complains otherwise)."""
	global _engine
	engine, _engine = _engine, None
	if engine is None:
		return
	try:
		engine.current()
		for texture in engine.uploads.values():
			texture.destroy()
		engine.uploads.clear()
		engine.targets.clear()
		engine.outputs.clear()
		engine.context.doneCurrent()
	except Exception:  # noqa: BLE001 - at exit, nothing to save
		pass


def eligible(effect, bevel) -> bool:
	"""Whether `render` can make this look (else the CPU does)."""
	if effect.model != 'field' or effect.wobble or effect.hover > 0:
		return False
	if effect.icon is not None:
		return False   # its parts have colours of their own, and the shaders take one ink
	if effect.core is not None and effect.coreAmount > 0:
		return False
	surface = bevel is not None and effect.shading == 'surface' or effect.gloss > 0 or effect.rim > 0 or effect.core is not None
	if bevel is not None and not surface:
		return False   # the flat bevel's strips
	return True


def render(layer, ctx, path):
	"""The goo picture of `path` for `layer` in `ctx` (texteffect `_gooContext`): a QPixmap (GUI thread), or None to use the CPU."""
	image = renderImage(layer, ctx, path)
	if image is None:
		return None
	from PySide6.QtGui import QPixmap
	return QPixmap.fromImage(image)


def renderImage(layer, ctx, path):
	"""`render` as a QImage, which a worker thread may make with the wgpu engine (the OpenGL one only on the GUI thread)."""
	global _failed
	try:
		return _render(layer, ctx, path)
	except _TooBig:
		return None
	except Exception:  # noqa: BLE001 - a driver that will not do it: the CPU makes every goo from now on
		import logging
		logging.getLogger(__name__).warning('goo on the GPU failed, using the CPU', exc_info=True)
		_failed = True
		return None


def _render(layer, ctx, path):
	from PySide6.QtCore import QThread
	from PySide6.QtWidgets import QApplication
	from LevityDash.lib.ui import goonative
	from scipy.ndimage import label
	effect, bevel = ctx.effect, ctx.bevel
	if not eligible(effect, bevel) or not available():
		return None
	if backend() == 'gl':
		app = QApplication.instance()
		if app is None or QThread.currentThread() is not app.thread():
			return None
	times = {}
	start = time.perf_counter()
	px = ctx.px
	letters = ctx.mask(path)
	solid = letters > 0.5
	erode = effect.erode * px
	core = solid & (goonative.edt(solid) > erode)
	parts, count = label(core, structure=np.ones((3, 3), bool))
	times['cpu'] = time.perf_counter() - start
	e = _engine
	e.begin()
	try:
		blobTex = _shape(e, ctx, letters, parts, count, erode)
		rgba = _light(e, layer, ctx, blobTex)
	finally:
		e.end()
	times['total'] = time.perf_counter() - start
	lastTimings.clear()
	lastTimings.update({k: v * 1000 for k, v in times.items()})
	return _image(rgba, ctx)


def _image(rgba, ctx):
	from PySide6.QtGui import QImage
	return QImage(rgba.data, ctx.w, ctx.hh, ctx.w * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()


def _shape(e, ctx, letters, parts, count, erode):
	"""The finished blob (`_gooField` and `_gooFinish`) as an engine texture: the shape of the letters' goo."""
	from scipy.ndimage import find_objects
	from LevityDash.lib.ui.frontends.PySide import texteffect as fx
	effect, px, W, H = ctx.effect, ctx.px, ctx.W, ctx.H
	boxes = find_objects(parts) if count else []
	k = max(0.25, effect.gooMerge * px)
	lettersTex = e.upload('letters', letters)
	if count:
		partsTex = e.upload('parts', parts.astype(np.float32))
		# Past `far` from the core nothing changes the picture (the blob ends at `grow`, the round blur reaches 4
		# sigma), so the floods stop there: a pixel farther out reads as far away.
		far = erode + effect.gooReach * px + 4.0 * effect.gooRound * px + k * 12.0 + 18.0
		toCore = e.distance('d-core', partsTex, W, H, match=False, reach=far)
		toRest = e.distance('d-rest', partsTex, W, H, match=False, invert=True, reach=far)
		nearest = e.target('nearest', W, H)
		e.run('signed', nearest, {'uMask': partsTex, 'uToIn': toCore, 'uToOut': toRest}, {'uMatch': 0})
		# Parts are ids 1..count: `> 0.5` is the core. Each part's pull is added inside its box plus its reach.
		reach = k * 12.0 + 2.0
		total, spare = e.target('total', W, H), e.target('total~', W, H)
		e.clear(total)
		for index, where in enumerate(boxes, start=1):
			if where is None:
				continue
			y0, y1 = max(0, int(where[0].start - reach)), min(H, int(where[0].stop + reach))
			x0, x1 = max(0, int(where[1].start - reach)), min(W, int(where[1].stop + reach))
			rect = (x0, y0, x1, y1)
			seeds = e.distance('d-part', partsTex, W, H, match=True, target=float(index), rect=rect)
			e.copy(total, spare)   # outside the rect the total carries over unchanged
			e.run('accum', spare, {'uTotal': e.tex(total), 'uNearest': e.tex(nearest), 'uParts': partsTex, 'uSeed': seeds},
			      {'uTarget': float(index), 'uK': float(k)}, rect)
			total, spare = spare, total
		sdf = e.target('sdf', W, H)
		e.run('sdf', sdf, {'uNearest': e.tex(nearest), 'uTotal': e.tex(total)}, {'uK': float(k)})
		sdfTex = e.tex(sdf)
	else:   # every stroke thinner than `erode`: the letters themselves
		toIn = e.distance('d-core', lettersTex, W, H)
		toOut = e.distance('d-rest', lettersTex, W, H, invert=True)
		sdf = e.target('sdf', W, H)
		e.run('signed', sdf, {'uMask': lettersTex, 'uToIn': toIn, 'uToOut': toOut}, {'uMatch': 0})
		sdfTex = e.tex(sdf)
	if (r := effect.gooRound * px) > 0.3:
		sdfTex = e.gaussian('round', sdfTex, W, H, r)
	grow = erode + effect.gooReach * px
	blob = e.target('blob', W, H)
	e.run('blob', blob, {'uSdf': sdfTex}, {'uErode': float(erode), 'uGrow': float(grow)})
	return _finish(e, ctx, e.tex(blob))


def _finish(e, ctx, blobTex):
	"""The finish (`_gooFinish`, field model) over a blob texture whose green channel is the core."""
	from LevityDash.lib.ui.frontends.PySide import texteffect as fx
	effect, px, W, H = ctx.effect, ctx.px, ctx.W, ctx.H
	if effect.blur > 0:
		radius = max(1.0, effect.blur * px)
		soft = e.conv('fin-x', blobTex, W, H, fx._kernel(effect.blurShape, radius), 0, 1)
		soft = e.conv('fin-y', soft, W, H, fx._kernel(effect.blurShape, max(0.5, radius * effect.blurAspect)), 1, 1)
		out = e.target('fin', W, H)
		e.run('finish', out, {'uSoft': soft, 'uBlob': blobTex},
		      {'uCut': 1, 'uLow': float(effect.finishCut - effect.finishRange / 2), 'uRange': float(effect.finishRange)})
		blobTex = e.tex(out)
	if effect.smooth > 0 and effect.smooth * px > 0.5:
		soft = e.conv('sm-x', blobTex, W, H, fx._kernel('gaussian', effect.smooth * px), 0, 1)
		soft = e.conv('sm-y', soft, W, H, fx._kernel('gaussian', max(0.5, effect.smooth * px)), 1, 1)
		out = e.target('smooth', W, H)
		e.run('finish', out, {'uSoft': soft, 'uBlob': blobTex}, {'uCut': 0, 'uLow': 0.0, 'uRange': 1.0})
		blobTex = e.tex(out)
	return blobTex


def _light(e, layer, ctx, blobTex):
	"""The surface (`_gooSurface`), the shadow (`_gooArrays`) and the compose (`_gooCompose`) of a finished blob texture:
	the 8-bit premultiplied RGBA array of the picture."""
	effect, bevel, shadow = ctx.effect, ctx.bevel, ctx.shadow
	px, W, H = ctx.px, ctx.W, ctx.H
	surface = bevel is not None and effect.shading == 'surface' or effect.gloss > 0 or effect.rim > 0 or effect.core is not None
	zTex = blobTex
	params, tone, tint = (0.0,) * 9, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
	if surface:
		dome = max(1.5, (effect.dome if effect.dome is not None else 1.7 * (bevel.depth if bevel is not None else 0.04)) * px)
		toOut = e.distance('d-blob', blobTex, W, H, invert=True, reach=dome + 4.0)   # the dome is flat past `dome`
		z = e.target('z', W, H)
		e.run('dome', z, {'uBlob': blobTex, 'uToOut': toOut}, {'uDome': float(dome), 'uRelief': float(effect.relief)})
		zTex = e.tex(z)
		softness = 0.18 * dome + (bevel.spread * px if bevel is not None else 0.0)
		if softness > 0.3:
			zTex = e.gaussian('zsoft', zTex, W, H, softness)
		params, tone, tint = layer._gooShadeParams(effect, bevel, ctx.tint)
	castTex, castScale, sc = blobTex, 0.0, (0.0, 0.0, 0.0)
	if shadow is not None:
		sx, sy = round(ctx.offset.x() * ctx.scale * ctx.ss), round(ctx.offset.y() * ctx.scale * ctx.ss)
		w, hh = ctx.w, ctx.hh
		# raised._blur is three box passes of half-width r each way: a near gaussian of variance r(r + 1), here in
		# output pixels
		blurred, layers = [], shadowstack.stack(sx, sy, ctx.soft * px)
		for name, layer_ in zip(('near', 'middle', 'far'), layers):
			down = e.target(f'cast-down-{name}', w, hh)
			e.run('down', down, {'uBlob': blobTex}, {'uShift': _Ints((round(layer_.dx), round(layer_.dy))), 'uSize': _Ints((W, H)), 'uSS': int(ctx.ss)})
			r = max(1, int(layer_.blur))
			blurred.append(e.gaussian(f'cast-{name}', e.tex(down), w, hh, math.sqrt(r * (r + 1)) / ctx.ss, mode=1))
		stacked = e.target('cast-stack', w, hh)
		e.run('stack', stacked, dict(zip(('uNear', 'uMiddle', 'uFar'), blurred)), {'uWeights': tuple(l.weight for l in layers)})
		castTex = e.tex(stacked)
		castScale, sc = layer._gooCast(shadow)
	ink = ctx.ink
	alpha = max(0.0, min(1.0, effect.strength)) * ink.alphaF()
	out = e.output(ctx.w, ctx.hh)
	e.run('compose', out, {'uBlob': blobTex, 'uZ': zTex, 'uCast': castTex},
	      {'uSize': _Ints((W, H)), 'uSS': int(ctx.ss), 'uSurface': int(surface), 'uShadow': int(shadow is not None),
	       'uInk': (ink.redF(), ink.greenF(), ink.blueF()), 'uLight': tuple(params[0:4]), 'uLook': tuple(params[4:8]),
	       'uMix': float(params[8]), 'uTone': tone, 'uTint': tint, 'uShadowColour': sc, 'uCastScale': float(castScale), 'uAlpha': float(alpha)}, linear=('uCast',))
	return e.read(out)


def blobArray(layer, ctx, letters):
	"""The finished blob (field and finish) of a letters mask as a float32 array, from the GPU: what a change animation's
	`Morph` starts from. None when the look or the engine is not up to it (the CPU makes it)."""
	if backend() != 'wgpu' or not eligible(ctx.effect, ctx.bevel) or not available():
		return None
	global _failed
	from LevityDash.lib.ui import goonative
	from scipy.ndimage import label
	try:
		effect, px = ctx.effect, ctx.px
		erode = effect.erode * px
		solid = letters > 0.5
		core = solid & (goonative.edt(solid) > erode)
		parts, count = label(core, structure=np.ones((3, 3), bool))
		e = _engine
		e.begin()
		try:
			tex = _shape(e, ctx, letters, parts, count, erode)
			return e.read_float(tex)
		finally:
			e.end()
	except _TooBig:
		return None
	except Exception:  # noqa: BLE001
		import logging
		logging.getLogger(__name__).warning('goo shape on the GPU failed, using the CPU', exc_info=True)
		_failed = True
		return None


def lightImage(layer, ctx, blob):
	"""A QImage of a finished blob (float32 array at `ctx`'s size, one source pixel per output pixel) lit, shadowed and
	composed on the GPU, or None."""
	if backend() != 'wgpu' or not eligible(ctx.effect, ctx.bevel) or not available():
		return None
	global _failed
	try:
		e = _engine
		e.begin()
		try:
			tex = e.upload('blob-in', np.ascontiguousarray(blob, np.float32))
			rgba = _light(e, layer, ctx, tex)
		finally:
			e.end()
		return _image(rgba, ctx)
	except _TooBig:
		return None
	except Exception:  # noqa: BLE001
		import logging
		logging.getLogger(__name__).warning('goo light on the GPU failed, using the CPU', exc_info=True)
		_failed = True
		return None
