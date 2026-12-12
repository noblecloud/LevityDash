"""The cloud sky (`canvas/shaders/clouds.frag`) drawn in an OpenGL 4.1 context of our own, off the window's frame.

Same arrangement as `blurgpu.py`: an offscreen context on a `QOffscreenSurface`, no widget, one fullscreen-triangle
pass into an FBO and one `glReadPixels` into numpy, GUI thread only. The cloud layer (`CloudSky`) normally marches the
clouds with a Canvas Painter custom brush inside the window's QRhi frame, which ends in an offscreen GPU frame the
main thread waits on. Here the frame is made beside the window and handed to the layer as a finished picture (the same
seam the child-process sky uses: `CloudSky._procTake` / `_prePaint`), so the window's frame only blits an image.

One shader source. `clouds.frag` is the only copy of the sky. The Canvas Painter build step (`devtools/sky_clouds/
build_shaders.py`) replaces its `QC_INCLUDE "customfrag.glsl"` line with the brush interface (`data1..data4`,
`globalAlpha`, `fragCoord`, `fragColor`); `shaderSource()` here does the same job for plain GLSL 4.1: it drops the
`#version` and `QC_INCLUDE` lines, puts the same names in front, renames the shader's `main` to `cloudMain` and wraps
it. So a change to `clouds.frag` reaches both paths with nothing to mirror; only the few interface lines below (PRELUDE and
WRAPPER) stand in for `customfrag.glsl`, and they must keep the names the shader reads. Inputs are exactly what
`CloudSky._skyData` gives the brush: four vec4 (`data1..data4`).

Two draws share the program:

* `render` is the cloud frame (mode 2, premultiplied) composited over the layer's ground, returned as a premultiplied
  RGBA8 `QImage` top row first, at the layer's own (reduced) size;
* `renderTrails` draws contrail segments (mode 1, one scissored quad each, in the order the brush strokes them) into a
  transparent picture at a scale of the window, for the layer to blit between trail ticks.

* `renderSky` is the widget-free sky (`CloudSkyDriver`): the same frame, blended over the one the context keeps (a
  persistent FBO and a constant-alpha blend, i.e. the layer's lerp of `clouds-accumulate`), so one finished sky picture
  per cloud frame is read back and nothing is accumulated in a window canvas.

Anything it cannot do (no GL 4.1, a shader that does not compile, a picture past the texture limit) answers None and
latches `_failed`; the caller then draws the old way. `LEVITY_CLOUD_GPU=1` or `[Sky] cloud-gpu = true` turns it on
(`enable()` from code), `0` off for good. Off, nothing here is imported by the layer. `lastTimings` holds the last
call's `render` and `readback` milliseconds, separately.
"""
from __future__ import annotations

import os
import pathlib
import re
import time
from typing import Optional

import numpy as np

__all__ = ['enable', 'enabled', 'available', 'render', 'renderSky', 'renderTrails', 'shaderSource', 'lastTimings', 'timingReport']

_on = os.environ.get('LEVITY_CLOUD_GPU', '').lower() in ('1', 'true', 'on', 'yes')
_off = os.environ.get('LEVITY_CLOUD_GPU', '').lower() in ('0', 'false', 'off', 'no')
_engine = None
_failed = False
lastTimings: dict = {}

SOURCE = pathlib.Path(__file__).parent / 'canvas' / 'shaders' / 'clouds.frag'

GL_TRIANGLES = 0x0004
GL_TEXTURE_2D = 0x0DE1
GL_TEXTURE0 = 0x84C0
GL_TEXTURE_MIN_FILTER = 0x2801
GL_TEXTURE_MAG_FILTER = 0x2800
GL_NEAREST = 0x2600
GL_TEXTURE_WRAP_S = 0x2802
GL_TEXTURE_WRAP_T = 0x2803
GL_CLAMP_TO_EDGE = 0x812F
GL_RGBA = 0x1908
GL_UNSIGNED_BYTE = 0x1401
GL_MAX_TEXTURE_SIZE = 0x0D33
GL_BLEND = 0x0BE2
GL_SCISSOR_TEST = 0x0C11
GL_COLOR_BUFFER_BIT = 0x4000
GL_ONE = 1
GL_ONE_MINUS_SRC_ALPHA = 0x0303
GL_CONSTANT_ALPHA = 0x8003
GL_ONE_MINUS_CONSTANT_ALPHA = 0x8004


def enable(on: bool = True) -> None:
	"""Use the GPU for this process (unless `LEVITY_CLOUD_GPU=0`)."""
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

#: What `customfrag.glsl` gives a Canvas Painter brush, as plain uniforms and one global.
PRELUDE = """#version 410 core
uniform vec4 data1;
uniform vec4 data2;
uniform vec4 data3;
uniform vec4 data4;
uniform float globalAlpha;
uniform vec2 uView;        // the target, pixels
uniform float uScale;      // target pixels per `fragCoord` unit (1 for the clouds, a share of the window for trails)
uniform float uHalf;       // trail strokes: half the stroke width in `fragCoord` units
uniform sampler2D uGround; // the ground the clouds go over (clouds only)
uniform int uHasGround;
out vec4 fragColor;
vec2 fragCoord;
#define packed packedShare   // a reserved word in GLSL 4.1 (the shader names a variable so)
"""

#: Entered instead of the shader's own `main`.
WRAPPER = """
void main() {
    // The brush's fragCoord is in canvas units, y down; gl_FragCoord has y up.
    fragCoord = vec2(gl_FragCoord.x, uView.y - gl_FragCoord.y) / uScale;
    int pk = int(data4.x + 0.5);
    if ((pk / 100) % 10 == 1) {
        // A contrail is a butt-capped stroke along its segment in the brush path: the same cut here.
        vec2 a = unpackPx(data4.y), b = unpackPx(data4.z);
        vec2 ab = b - a;
        float s0 = dot(fragCoord - a, ab) / max(dot(ab, ab), 1e-3);
        if (s0 < 0.0 || s0 > 1.0) discard;
        vec2 side = fragCoord - (a + ab * s0);
        if (length(side) > uHalf) discard;
    }
    cloudMain();
    if (uHasGround == 1) {
        vec3 g = texelFetch(uGround, ivec2(int(gl_FragCoord.x), int(uView.y) - 1 - int(gl_FragCoord.y)), 0).rgb;
        fragColor = vec4(fragColor.rgb + g * (1.0 - fragColor.a), 1.0);
    }
}
"""


def shaderSource(text: Optional[str] = None) -> str:
	"""`clouds.frag` as plain GLSL 4.1: the brush interface in front, its `main` renamed, a wrapper behind."""
	text = SOURCE.read_text() if text is None else text
	text = re.sub(r'^\s*#version[^\n]*\n', '', text, count=1)
	text = re.sub(r'QC_INCLUDE\s+"[^"]+"', '', text)
	text, count = re.subn(r'void\s+main\s*\(\s*\)', 'void cloudMain()', text)
	if count != 1:
		raise RuntimeError('clouds.frag: expected exactly one main()')
	return PRELUDE + text + WRAPPER


class _Engine:
	"""One offscreen context, the cloud program, and the targets by size."""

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
		self.program = QOpenGLShaderProgram()
		ok = self.program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, VERTEX)
		ok = ok and self.program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, shaderSource())
		if not ok or not self.program.link():
			raise RuntimeError(f'cloud shader: {self.program.log()}')
		buffer = np.zeros(1, np.int32)
		self.gl.glGetIntegerv(GL_MAX_TEXTURE_SIZE, buffer)
		self.maxSize = int(buffer[0]) or 4096
		self.targets: dict = {}
		self.ground = None
		self.groundKey = None

	def current(self):
		if not self.context.makeCurrent(self.surface):
			raise RuntimeError('cannot make the cloud GPU context current')

	def target(self, name: str, w: int, h: int):
		from PySide6.QtCore import QSize
		from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat
		key = (name, w, h)
		fbo = self.targets.get(key)
		if fbo is None:
			for old in [k for k in self.targets if k[0] == name]:
				del self.targets[old]
			f = QOpenGLFramebufferObjectFormat()
			f.setInternalTextureFormat(0x8058)  # GL_RGBA8
			fbo = self.targets[key] = QOpenGLFramebufferObject(QSize(w, h), f)
		return fbo

	def uploadGround(self, image, key) -> None:
		"""The ground (premultiplied RGBA8888, top row first) as a texture, kept until `key` changes."""
		from PySide6.QtOpenGL import QOpenGLTexture
		if key is not None and key == self.groundKey and self.ground is not None:
			return
		w, h = image.width(), image.height()
		pixels = np.frombuffer(image.constBits(), np.uint8, count=image.sizeInBytes()).reshape(h, image.bytesPerLine())[:, :w * 4]
		texture = self.ground
		if texture is None or (texture.width(), texture.height()) != (w, h):
			if texture is not None:
				texture.destroy()
			texture = QOpenGLTexture(QOpenGLTexture.Target.Target2D)
			texture.setFormat(QOpenGLTexture.TextureFormat.RGBA8_UNorm)
			texture.setSize(w, h)
			texture.setMipLevels(1)
			texture.allocateStorage()
			self.ground = texture
		texture.setData(QOpenGLTexture.PixelFormat.RGBA, QOpenGLTexture.PixelType.UInt8, np.ascontiguousarray(pixels).tobytes())
		self.groundKey = key

	def begin(self, fbo, scale: float, hasGround: bool) -> None:
		gl = self.gl
		p = self.program
		fbo.bind()
		gl.glViewport(0, 0, fbo.width(), fbo.height())
		p.bind()
		self.vao.bind()
		p.setUniformValue1f(p.uniformLocation('globalAlpha'), 1.0)
		gl.glUniform2f(p.uniformLocation('uView'), float(fbo.width()), float(fbo.height()))
		p.setUniformValue1f(p.uniformLocation('uScale'), float(scale))
		p.setUniformValue1i(p.uniformLocation('uHasGround'), int(hasGround))
		gl.glActiveTexture(GL_TEXTURE0)
		if hasGround and self.ground is not None:
			gl.glBindTexture(GL_TEXTURE_2D, self.ground.textureId())
			for parameter, value in ((GL_TEXTURE_MIN_FILTER, GL_NEAREST), (GL_TEXTURE_MAG_FILTER, GL_NEAREST),
			                         (GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE), (GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)):
				gl.glTexParameteri(GL_TEXTURE_2D, parameter, value)
		p.setUniformValue1i(p.uniformLocation('uGround'), 0)

	def data(self, data) -> None:
		gl = self.gl
		p = self.program
		for name, row in zip(('data1', 'data2', 'data3', 'data4'), data):
			gl.glUniform4f(p.uniformLocation(name), *[float(v) for v in row])

	def read(self, fbo, w: int, h: int) -> np.ndarray:
		out = np.empty((h, w, 4), np.uint8)
		fbo.bind()
		self.ex.glReadPixels(0, 0, w, h, GL_RGBA, GL_UNSIGNED_BYTE, out)
		return np.ascontiguousarray(out[::-1])  # GL reads bottom row first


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
		except Exception:  # noqa: BLE001 - no GL 4.1 here, or the shader does not build: the layer draws its own clouds
			import logging
			logging.getLogger(__name__).warning('cloud GPU: no OpenGL 4.1 context or the shader did not build, using the brush path', exc_info=True)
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
		if engine.ground is not None:
			engine.ground.destroy()
		engine.targets.clear()
		engine.context.doneCurrent()
	except Exception:  # noqa: BLE001 - at exit, nothing to save
		pass


def _guarded(work, *args):
	global _failed
	try:
		return work(*args)
	except Exception:  # noqa: BLE001 - a driver that will not do it: the layer draws its clouds the old way from now on
		import logging
		logging.getLogger(__name__).warning('cloud pass on the GPU failed, using the brush path', exc_info=True)
		_failed = True
		return None


_sums: dict = {}
_counts: dict = {}


def _note(timings: dict) -> None:
	"""`lastTimings` is the last call's; the sums and counts behind `timingReport` are the calls since the last report."""
	lastTimings.clear()
	lastTimings.update(timings)
	for name, value in timings.items():
		if name != 'segments':
			_sums[name] = _sums.get(name, 0.0) + value
			_counts[name] = _counts.get(name, 0) + 1


def timingReport(reset: bool = True) -> dict:
	"""`{name: (average ms, calls)}` since the last report, e.g. `render`, `readback`, `trails-render`, `trails-readback`."""
	report = {name: (_sums[name] / _counts[name], _counts[name]) for name in _sums if _counts.get(name)}
	if reset:
		_sums.clear()
		_counts.clear()
	return report


def _gui() -> bool:
	from PySide6.QtCore import QThread
	from PySide6.QtWidgets import QApplication
	app = QApplication.instance()
	return available() and app is not None and QThread.currentThread() is app.thread()


def _image(pixels: np.ndarray):
	from PySide6.QtGui import QImage
	h, w = pixels.shape[:2]
	return QImage(pixels.data, w, h, w * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()


def render(w: int, h: int, data, ground=None, groundKey=None):
	"""One cloud frame at `w` x `h`: `data` is `CloudSky._skyData(w, h, 2)`, `ground` the layer's ground (a premultiplied
	RGBA8888 `QImage` of the same size) for the clouds to go over, `groundKey` says when it changed. A premultiplied
	RGBA8888 `QImage`, or None to draw the old way."""
	return _guarded(_render, w, h, data, ground, groundKey)


def _render(w, h, data, ground, groundKey):
	if not _gui():
		return None
	e = _engine
	if w < 1 or h < 1 or max(w, h) > e.maxSize:
		return None
	start = time.perf_counter()
	e.current()
	withGround = ground is not None and (ground.width(), ground.height()) == (w, h)
	if withGround:
		e.uploadGround(ground, groundKey)
	fbo = e.target('clouds', w, h)
	e.begin(fbo, 1.0, withGround)
	e.gl.glDisable(GL_BLEND)
	e.gl.glDisable(GL_SCISSOR_TEST)
	e.data(data)
	e.program.setUniformValue1f(e.program.uniformLocation('uHalf'), 0.0)
	e.gl.glDrawArrays(GL_TRIANGLES, 0, 3)
	e.gl.glFinish()
	mid = time.perf_counter()
	pixels = e.read(fbo, w, h)
	end = time.perf_counter()
	_note({'render': (mid - start) * 1000, 'readback': (end - mid) * 1000})
	return _image(pixels)


def renderSky(w: int, h: int, data, ground, groundKey, alpha: float = 1.0):
	"""One cloud frame blended over the sky this context keeps: `alpha` 1 replaces it (a first frame, a new size, a big change
	of light), less is the lerp of `clouds-accumulate`. Returns the kept sky as an opaque premultiplied RGBA8888 `QImage` of
	`w` x `h` (top row first), or None to draw the plain ground. `ground` is required: the picture is ground plus clouds."""
	return _guarded(_renderSky, w, h, data, ground, groundKey, alpha)


def _renderSky(w, h, data, ground, groundKey, alpha):
	if not _gui() or ground is None:
		return None
	e = _engine
	if w < 1 or h < 1 or max(w, h) > e.maxSize or (ground.width(), ground.height()) != (w, h):
		return None
	start = time.perf_counter()
	e.current()
	e.uploadGround(ground, groundKey)
	created = ('sky', w, h) not in e.targets
	fbo = e.target('sky', w, h)
	e.begin(fbo, 1.0, True)
	gl = e.gl
	gl.glDisable(GL_SCISSOR_TEST)
	if created or alpha >= 0.999:
		gl.glDisable(GL_BLEND)
	else:
		gl.glEnable(GL_BLEND)
		gl.glBlendColor(0.0, 0.0, 0.0, float(max(0.0, min(1.0, alpha))))
		gl.glBlendFunc(GL_CONSTANT_ALPHA, GL_ONE_MINUS_CONSTANT_ALPHA)
	e.data(data)
	e.program.setUniformValue1f(e.program.uniformLocation('uHalf'), 0.0)
	gl.glDrawArrays(GL_TRIANGLES, 0, 3)
	gl.glDisable(GL_BLEND)
	gl.glFinish()
	mid = time.perf_counter()
	pixels = e.read(fbo, w, h)
	end = time.perf_counter()
	_note({'render': (mid - start) * 1000, 'readback': (end - mid) * 1000})
	return _image(pixels)


def renderTrails(w: int, h: int, scale: float, segments):
	"""Contrail segments (mode 1) into a transparent premultiplied picture of `ceil(w * scale)` x `ceil(h * scale)`:
	`segments` is a list of `(data, half, (x0, y0, x1, y1))`, `data` the brush's four vec4 for the segment, `half` half
	its stroke width and the box its stroke covers, all in the window's logical pixels (`w` x `h`). Drawn in order, each
	over the last, as the brush strokes them. None to draw the old way."""
	return _guarded(_renderTrails, w, h, scale, segments)


def _renderTrails(w, h, scale, segments):
	if not _gui():
		return None
	e = _engine
	pw, ph = max(1, round(w * scale)), max(1, round(h * scale))
	if max(pw, ph) > e.maxSize:
		return None
	start = time.perf_counter()
	e.current()
	fbo = e.target('trails', pw, ph)
	e.begin(fbo, pw / max(1.0, w), False)
	gl = e.gl
	gl.glDisable(GL_SCISSOR_TEST)
	gl.glClearColor(0.0, 0.0, 0.0, 0.0)
	gl.glClear(GL_COLOR_BUFFER_BIT)
	gl.glEnable(GL_BLEND)
	gl.glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA)
	gl.glEnable(GL_SCISSOR_TEST)
	sx, sy = pw / max(1.0, w), ph / max(1.0, h)
	half = e.program.uniformLocation('uHalf')
	for data, halfWidth, (x0, y0, x1, y1) in segments:
		mx, my = (halfWidth + 1.0) * sx + 2, (halfWidth + 1.0) * sy + 2  # the stroke's own width, plus a pixel or two
		left, right = max(0, int(min(x0, x1) * sx - mx)), min(pw, int(max(x0, x1) * sx + mx) + 1)
		top, bottom = max(0, int(min(y0, y1) * sy - my)), min(ph, int(max(y0, y1) * sy + my) + 1)
		if right <= left or bottom <= top:
			continue
		e.data(data)
		e.program.setUniformValue1f(half, float(halfWidth))
		gl.glScissor(left, ph - bottom, right - left, bottom - top)  # scissor is y up
		gl.glDrawArrays(GL_TRIANGLES, 0, 3)
	gl.glDisable(GL_SCISSOR_TEST)
	gl.glDisable(GL_BLEND)
	gl.glFinish()
	mid = time.perf_counter()
	pixels = e.read(fbo, pw, ph)
	end = time.perf_counter()
	_note({'trails-render': (mid - start) * 1000, 'trails-readback': (end - mid) * 1000, 'segments': len(segments)})
	return _image(pixels)
