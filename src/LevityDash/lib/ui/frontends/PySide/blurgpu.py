"""The graph strip's progressive blur (`lib/ui/progressiveblur.py`) on the GPU: shader passes in an offscreen OpenGL 4.1 context.

The CPU path (`progressiveblur.blend`) stays the reference and the fallback. Here the same picture is made in a context
of our own on an offscreen surface and read back as an 8-bit premultiplied image: no QOpenGLWidget, nothing synchronised
with the window's repaint (that is what stalled the GPU sky on the wall display). One call is a handful of passes over
the item's picture and one `glReadPixels`.

The passes, each over the whole picture:

1. a gaussian along the first axis whose width grows with the ramp (eased, 0 before it, `radius` at its end);
2. the same along the other axis, then the dimming and the colour boost, all by how far along the ramp the pixel is;
3. the chromatic aberration: red and blue pulled apart along x.

The CPU blends a mip chain; here the gaussian is real, so the two differ by a little in how the blur looks, never in where
it starts, how fast it grows, or what colour it ends up (`devtools/blur_gpu_compare.py` prints the difference).

Only the GUI thread may use it (`render` checks). `LEVITY_BLUR_GPU=1` turns it on for this process, `0` off for good;
`enable()` does the same from code. Anything it cannot do (a picture past the texture limit, no OpenGL 4.1) answers None
from `render`, and the caller blurs on the CPU as before.
"""
from __future__ import annotations

import math
import os
import time
from typing import Optional

import numpy as np

__all__ = ['enable', 'enabled', 'available', 'render', 'lastTimings']

_on = os.environ.get('LEVITY_BLUR_GPU', '').lower() in ('1', 'true', 'on', 'yes')
_off = os.environ.get('LEVITY_BLUR_GPU', '').lower() in ('0', 'false', 'off', 'no')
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
GL_RGBA = 0x1908
GL_UNSIGNED_BYTE = 0x1401
GL_RGBA16F = 0x881A
GL_RGBA8 = 0x8058
GL_MAX_TEXTURE_SIZE = 0x0D33

CURVE = float(os.environ.get('LEVITY_BLUR_CURVE', '1.6'))
LINEAR = 0 if os.environ.get('LEVITY_BLUR_LINEAR', '1').lower() in ('0', 'false', 'off') else 1   # blur in linear light
MAX_TAPS = 40   # taps each side of a pixel per pass; wider blurs step further between taps (the texture is read linearly)


def enable(on: bool = True) -> None:
	"""Use the GPU for this process (unless `LEVITY_BLUR_GPU=0`)."""
	global _on
	_on = on


def enabled() -> bool:
	return _on and not _off and not _failed


VERTEX = """#version 410 core
void main() {
    vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}
"""

HEAD = """#version 410 core
out vec4 color;
uniform sampler2D uSrc;
uniform ivec2 uSize;       // the picture, pixels
uniform int uRamp;         // 0: the ramp runs along x (left / right edge), 1: along y
uniform vec2 uSpan;        // where the ramp starts and ends, as shares of the picture along its axis
uniform int uReverse;      // 1: the sharp side is the far one (edge right / bottom)
uniform float uCurve;      // >1 holds the blur back early in the ramp, as the CPU's mip blend does
uniform float uSigma;      // the gaussian's width at the end of the ramp, pixels

// How far along the (eased) ramp this pixel is: 0 before it, 1 from its end.
float ramp(ivec2 p) {
    float n = float(uRamp == 0 ? uSize.x : uSize.y);
    float x = (float(uRamp == 0 ? p.x : p.y) + 0.5) / n;
    float t = clamp((x - uSpan.x) / max(uSpan.y - uSpan.x, 1e-6), 0.0, 1.0);
    if (uReverse == 1) t = 1.0 - t;
    return t;
}
float ease(float u) { return u * u * (3.0 - 2.0 * u); }
uniform int uDecode;       // 1: the source holds sRGB-encoded colour; average it as light, not as code values
vec3 decode(vec3 v) { return mix(v / 12.92, pow((v + 0.055) / 1.055, vec3(2.4)), step(0.04045, v)); }
vec3 encode(vec3 v) { return mix(v * 12.92, 1.055 * pow(v, vec3(1.0 / 2.4)) - 0.055, step(0.0031308, v)); }
vec4 at(vec2 p) {
    // outside the picture is empty (as on the CPU, whose picture is padded with nothing), not the edge row repeated
    if (p.x < 0.0 || p.y < 0.0 || p.x > float(uSize.x) - 1.0 || p.y > float(uSize.y) - 1.0) return vec4(0.0);
    vec4 c = texture(uSrc, (p + 0.5) / vec2(uSize));
    if (uDecode == 1 && c.a > 0.0) c.rgb = decode(c.rgb / c.a) * c.a;   // premultiplied sRGB -> premultiplied linear light
    return c;
}
"""

BLUR = HEAD + """
uniform int uAxis;         // 0: blur along x, 1: along y
uniform int uTaps;
void main() {
    ivec2 p = ivec2(gl_FragCoord.xy);
    float sigma = pow(ease(ramp(p)), uCurve) * uSigma;
    vec4 c0 = at(vec2(p));
    if (sigma < 0.25) { color = c0; return; }
    int r = min(uTaps, int(ceil(3.0 * sigma)));
    float stride = max(1.0, ceil(3.0 * sigma / float(uTaps)));
    vec2 dir = uAxis == 0 ? vec2(1.0, 0.0) : vec2(0.0, 1.0);
    vec4 sum = c0;
    float total = 1.0;
    for (int i = 1; i <= uTaps; i++) {
        if (i > r) break;
        float d = float(i) * stride;
        float w = exp(-0.5 * d * d / (sigma * sigma));
        sum += w * (at(vec2(p) + dir * d) + at(vec2(p) - dir * d));
        total += 2.0 * w;
    }
    color = sum / total;
}
"""

# The second blur, then dim and saturate by the ramp: the same wording as `progressiveblur._finish`.
BLUR2 = BLUR.replace("""void main() {
    ivec2 p = ivec2(gl_FragCoord.xy);
    float sigma = pow(ease(ramp(p)), uCurve) * uSigma;
    vec4 c0 = at(vec2(p));
    if (sigma < 0.25) { color = c0; return; }""", """uniform float uDim;
uniform float uSat;
vec4 finish(vec4 c, float t) {
    c *= mix(1.0, uDim, ease(t));
    float k = 1.0 + (uSat - 1.0) * t;
    float grey = dot(c.rgb, vec3(0.2126, 0.7152, 0.0722));
    c.rgb = clamp(vec3(grey) + (c.rgb - vec3(grey)) * k, 0.0, c.a);
    return c;
}
void main() {
    ivec2 p = ivec2(gl_FragCoord.xy);
    float t = ramp(p);
    float sigma = pow(ease(t), uCurve) * uSigma;
    vec4 c0 = at(vec2(p));
    if (sigma < 0.25) { color = finish(c0, t); return; }""").replace("    color = sum / total;\n}", "    color = finish(sum / total, t);\n}")

ABERRATION = HEAD + """
uniform int uEncode;       // 1: the source is linear light; write sRGB
uniform float uShift;      // pixels at the end of the ramp
void main() {
    ivec2 p = ivec2(gl_FragCoord.xy);
    float d = uShift * ramp(p);
    vec4 c = at(vec2(p));
    float r = at(vec2(p) + vec2(d, 0.0)).r;
    float b = at(vec2(p) - vec2(d, 0.0)).b;
    vec4 o = vec4(min(r, c.a), c.g, min(b, c.a), c.a);
    if (uEncode == 1 && o.a > 0.0) o.rgb = encode(clamp(o.rgb / o.a, 0.0, 1.0)) * o.a;
    color = o;
}
"""


class _Engine:
	"""One offscreen context, its programs, and the targets by size."""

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
		for name, source in (('blur', BLUR), ('blur2', BLUR2), ('aberration', ABERRATION)):
			program = QOpenGLShaderProgram()
			ok = program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, VERTEX)
			ok = ok and program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, source)
			if not ok or not program.link():
				raise RuntimeError(f'blur shader {name}: {program.log()}')
			self.programs[name] = program
		buffer = np.zeros(1, np.int32)
		self.gl.glGetIntegerv(GL_MAX_TEXTURE_SIZE, buffer)
		self.maxSize = int(buffer[0]) or 4096
		self.targets: dict = {}
		self.source = None

	def current(self):
		if not self.context.makeCurrent(self.surface):
			raise RuntimeError('cannot make the blur GPU context current')

	def target(self, name: str, w: int, h: int, fmt: int = GL_RGBA16F):
		from PySide6.QtCore import QSize
		from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat
		key = (name, w, h)
		fbo = self.targets.get(key)
		if fbo is None:
			for old in [k for k in self.targets if k[0] == name]:
				del self.targets[old]
			f = QOpenGLFramebufferObjectFormat()
			f.setInternalTextureFormat(fmt)
			fbo = self.targets[key] = QOpenGLFramebufferObject(QSize(w, h), f)
		return fbo

	def upload(self, rgba: np.ndarray) -> int:
		"""The picture as an 8-bit RGBA texture (kept, reallocated on a new size)."""
		from PySide6.QtOpenGL import QOpenGLTexture
		h, w = rgba.shape[:2]
		texture = self.source
		if texture is None or (texture.width(), texture.height()) != (w, h):
			if texture is not None:
				texture.destroy()
			texture = QOpenGLTexture(QOpenGLTexture.Target.Target2D)
			texture.setFormat(QOpenGLTexture.TextureFormat.RGBA8_UNorm)
			texture.setSize(w, h)
			texture.setMipLevels(1)
			texture.allocateStorage()
			self.source = texture
		texture.setData(QOpenGLTexture.PixelFormat.RGBA, QOpenGLTexture.PixelType.UInt8, np.ascontiguousarray(rgba).tobytes())
		return texture.textureId()

	def run(self, program: str, fbo, source: int, uniforms: dict):
		gl = self.gl
		p = self.programs[program]
		fbo.bind()
		gl.glViewport(0, 0, fbo.width(), fbo.height())
		p.bind()
		gl.glActiveTexture(GL_TEXTURE0)
		gl.glBindTexture(GL_TEXTURE_2D, source)
		for parameter, value in ((GL_TEXTURE_MIN_FILTER, GL_LINEAR), (GL_TEXTURE_MAG_FILTER, GL_LINEAR),
		                         (GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE), (GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)):
			gl.glTexParameteri(GL_TEXTURE_2D, parameter, value)
		p.setUniformValue1i(p.uniformLocation('uSrc'), 0)
		for name, value in uniforms.items():
			location = p.uniformLocation(name)
			if name == 'uSize':
				gl.glUniform2i(location, int(value[0]), int(value[1]))
			elif isinstance(value, (bool, int)):
				p.setUniformValue1i(location, int(value))
			elif isinstance(value, float):
				p.setUniformValue1f(location, value)
			else:
				p.setUniformValue(location, *[float(v) for v in value])
		gl.glDrawArrays(GL_TRIANGLES, 0, 3)


def available() -> bool:
	"""Whether the GPU path is on and has a working context (made on first ask, on the GUI thread)."""
	global _engine, _failed
	if not enabled():
		return False
	if _engine is None:
		from PySide6.QtCore import QThread
		from PySide6.QtWidgets import QApplication
		app = QApplication.instance()
		if app is None or QThread.currentThread() is not app.thread():
			return False
		try:
			_engine = _Engine()
		except Exception:  # noqa: BLE001 - no GL 4.1 here: the CPU blurs every strip
			_failed = True
			return False
		app.aboutToQuit.connect(_shutdown)
	return True


def _shutdown() -> None:
	"""Free the GPU objects while their context is still current (Qt complains otherwise)."""
	global _engine
	engine, _engine = _engine, None
	if engine is None:
		return
	try:
		engine.current()
		if engine.source is not None:
			engine.source.destroy()
		engine.targets.clear()
		engine.context.doneCurrent()
	except Exception:  # noqa: BLE001 - at exit, nothing to save
		pass


def render(image, setting, pad: int = 0):
	"""`image` blurred as `setting` says (`progressiveblur.blend`'s arguments): a premultiplied ARGB `QImage`, or None to use the CPU."""
	global _failed
	try:
		return _render(image, setting, pad)
	except Exception:  # noqa: BLE001 - a driver that will not do it: the CPU blurs every strip from now on
		import logging
		logging.getLogger(__name__).warning('progressive blur on the GPU failed, using the CPU', exc_info=True)
		_failed = True
		return None


def _render(image, setting, pad):
	from PySide6.QtCore import QThread
	from PySide6.QtGui import QImage
	from PySide6.QtWidgets import QApplication
	if not available():
		return None
	app = QApplication.instance()
	if app is None or QThread.currentThread() is not app.thread():
		return None
	e = _engine
	w, h = image.width(), image.height()
	if w < 1 or h < 1 or max(w, h) > e.maxSize:
		return None
	times = {}
	start = time.perf_counter()
	horizontal = setting.edge in ('left', 'right')
	reverse = setting.edge in ('right', 'bottom')
	whole = w if horizontal else h
	length = whole - 2 * pad
	a, b = (1 - setting.end, 1 - setting.start) if reverse else (setting.start, setting.end)
	a, b = (pad + a * length) / whole, (pad + b * length) / whole
	# `progressiveblur.blend`: the last mip level blurs over about `radius` pixels; as a gaussian that is a sigma of half.
	sigma = max(0.5, 0.5 * setting.radius * length)

	rgba = image.convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
	pixels = np.frombuffer(rgba.constBits(), np.uint8, count=rgba.sizeInBytes()).reshape(h, rgba.bytesPerLine())[:, :w * 4].reshape(h, w, 4)
	e.current()
	e.vao.bind()
	source = e.upload(pixels)
	common = {'uSize': (w, h), 'uRamp': 0 if horizontal else 1, 'uSpan': (a, b), 'uReverse': int(reverse), 'uSigma': float(sigma), 'uCurve': CURVE,
	          'uTaps': MAX_TAPS}
	first = e.target('blur-1', w, h)
	e.run('blur', first, source, {**common, 'uAxis': 0, 'uDecode': LINEAR})
	second = e.target('blur-2', w, h)
	e.run('blur2', second, first.texture(), {**common, 'uAxis': 1, 'uDim': float(setting.dim), 'uSat': float(setting.saturate)})
	final = second
	if setting.aberration:
		shifted = e.target('aberration', w, h, GL_RGBA8)
		e.run('aberration', shifted, second.texture(), {**common, 'uShift': float(setting.aberration * length), 'uEncode': LINEAR})
		final = shifted
	else:
		# the last target is 16-bit float; the read-back wants bytes: one more cheap pass keeps a single read path
		shifted = e.target('copy', w, h, GL_RGBA8)
		e.run('aberration', shifted, second.texture(), {**common, 'uShift': 0.0, 'uEncode': LINEAR})
		final = shifted
	out = np.empty((h, w, 4), np.uint8)
	final.bind()
	e.ex.glReadPixels(0, 0, w, h, GL_RGBA, GL_UNSIGNED_BYTE, out)
	final.release()
	times['total'] = time.perf_counter() - start
	lastTimings.clear()
	lastTimings.update({k: v * 1000 for k, v in times.items()})
	picture = QImage(out.data, w, h, w * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()
	return picture.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
