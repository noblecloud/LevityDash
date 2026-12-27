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

import logging
import os
import pathlib
import re
import time
from typing import Optional

import numpy as np

__all__ = ['enable', 'enabled', 'available', 'render', 'renderSky', 'renderTrails', 'shaderSource', 'lastTimings', 'timingReport',
           'info', 'slow', 'shutdown', 'reset', 'slowMs', 'pictureStats', 'setGroundOnCpu', 'groundOnCpu']

log = logging.getLogger(__name__)

_on = os.environ.get('LEVITY_CLOUD_GPU', '').lower() in ('1', 'true', 'on', 'yes')
_off = os.environ.get('LEVITY_CLOUD_GPU', '').lower() in ('0', 'false', 'off', 'no')
_engine = None
_ownerThread = None
_failed = False
lastTimings: dict = {}
#: What the context turned out to be (vendor, renderer, version, format, shader compile and link ms), once it is made.
info: dict = {}
#: Test hook: the shader text to build instead of `clouds.frag` (`shaderSource(text)`), used when the engine is made.
_sourceText: Optional[str] = None
#: Composite the clouds over the ground in numpy instead of sampling the ground texture in the shader (`setGroundOnCpu`).
_groundOnCpu = False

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
GL_TEXTURE_MAX_LEVEL = 0x813D
GL_TEXTURE_BASE_LEVEL = 0x813C
GL_VENDOR, GL_RENDERER, GL_VERSION = 0x1F00, 0x1F01, 0x1F02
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
uniform vec2 uOrigin;      // trails: where the target's top left is in `fragCoord` units (a picture of the area the trails cover)
uniform sampler2D tex;     // the brush path's light cache; the GL path never sets it (`skydraw.withoutLight` clears the flag)
uniform sampler2D uGround; // the ground the clouds go over (clouds only)
uniform int uHasGround;
uniform int uDebug;        // 0 normal; 1 alpha as grey, 2 raw rgb, 3 NaN/Inf map, 4 ground only (cloudMain skipped); a probe aid
out vec4 fragColor;
vec2 fragCoord;
#define packed packedShare   // a reserved word in GLSL 4.1 (the shader names a variable so)
"""

#: Entered instead of the shader's own `main`.
WRAPPER = """
bool badColour(vec4 c) {
    return any(isnan(c)) || any(isinf(c));
}

void main() {
    // The brush's fragCoord is in canvas units, y down; gl_FragCoord has y up.
    fragCoord = uOrigin + vec2(gl_FragCoord.x, uView.y - gl_FragCoord.y) / uScale;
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
    fragColor = vec4(0.0);
    if (uDebug != 4) cloudMain();
    vec4 raw = fragColor;
    if (uDebug == 1) { fragColor = vec4(vec3(raw.a), 1.0); return; }
    if (uDebug == 2) { fragColor = vec4(raw.rgb, 1.0); return; }
    if (uDebug == 3) { fragColor = badColour(raw) ? vec4(1.0, 0.0, 0.0, 1.0) : vec4(0.0, 0.35, 0.0, 1.0); return; }
    // A NaN or Inf out of the march (a driver that divides or takes a power differently from the one this was written
    // on) is no cloud: it must not reach the kept sky, where blending would carry it into every later frame.
    if (badColour(fragColor)) fragColor = vec4(0.0);
    fragColor = clamp(fragColor, 0.0, 1.0);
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


_slowAt: dict = {}


def slow(step: str, started: float, limit: float = 50.0) -> float:
	"""Milliseconds since `started` (a `perf_counter`); a GUI-thread step over `limit` ms is logged at WARNING by name, once
	a minute per step at most, so a display that logs only warnings still says where its time went."""
	return slowMs(step, (time.perf_counter() - started) * 1000, limit)


def slowMs(step: str, ms: float, limit: float = 50.0, where: str = 'the GUI thread', extra: str = '') -> float:
	"""`ms` of `step`; over `limit` it is logged at WARNING (once a minute per step), saying `where` it ran (the GUI thread by default)."""
	if ms > limit:
		now = time.monotonic()
		if now - _slowAt.get(step, -1e9) >= 60.0:
			_slowAt[step] = now
			log.warning(f'cloud sky: {step} took {ms:.0f} ms on {where}{extra}')
	return ms


def pixelsOf(image) -> np.ndarray:
	"""An H x W x 4 uint8 view of a 4-byte-per-pixel `QImage` (a view: copy it if the image goes)."""
	return np.frombuffer(image.constBits(), np.uint8, count=image.sizeInBytes()).reshape(image.height(), image.bytesPerLine())[:, :image.width() * 4].reshape(image.height(), image.width(), 4)


def pictureStats(image) -> dict:
	"""Mean red, green, blue and alpha (0..1), mean luma and the share of near-black pixels, of a RGBA-ish `QImage`, on a coarse sample."""
	a = pixelsOf(image)
	step = max(1, max(a.shape[0], a.shape[1]) // 160)
	a = a[::step, ::step].astype(np.float32) / 255.0
	mean = a.reshape(-1, 4).mean(axis=0)
	luma = float((a[..., :3] @ np.array([0.2126, 0.7152, 0.0722], np.float32)).mean())
	dark = float((a[..., :3].max(axis=-1) < 0.05).mean())
	return {'r': float(mean[0]), 'g': float(mean[1]), 'b': float(mean[2]), 'a': float(mean[3]), 'luma': luma, 'dark': dark}


def describe(stats: dict) -> str:
	return f"rgb {stats['r']:.2f} {stats['g']:.2f} {stats['b']:.2f} alpha {stats['a']:.2f} luma {stats['luma']:.2f} near-black {stats['dark'] * 100:.0f}%"


class _Native:
	"""A few GL entry points called through ctypes. ctypes lets go of the GIL for the whole of a foreign call; PySide's own wrappers of
	`glFinish`, `glDrawArrays` and `glReadPixels` do not, so in a render thread they freeze every Python callback of the GUI thread for
	as long as the GPU takes (a driver's first-draw shader compile included: Apple's took 64 s). Each falls back to the PySide call
	when the entry point is not found (and on Windows, whose calling convention is not the one used here)."""

	def __init__(self, context, gl, ex):
		import ctypes
		self.gl, self.ex = gl, ex
		self._finish = self._draw = self._read = None
		if os.name == 'nt':
			return

		def entry(name, restype, *argtypes):
			address = int(context.getProcAddress(name.encode()) or 0)
			return ctypes.CFUNCTYPE(restype, *argtypes)(address) if address else None

		try:
			self._finish = entry('glFinish', None)
			self._draw = entry('glDrawArrays', None, ctypes.c_uint, ctypes.c_int, ctypes.c_int)
			self._read = entry('glReadPixels', None, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p)
		except Exception:  # noqa: BLE001 - the PySide calls then
			self._finish = self._draw = self._read = None

	def finish(self):
		(self._finish or self.gl.glFinish)()

	def draw(self, mode, first, count):
		(self._draw or self.gl.glDrawArrays)(mode, first, count)

	def read(self, x, y, w, h, fmt, kind, out):
		if self._read is not None:
			self._read(x, y, w, h, fmt, kind, out.ctypes.data)
		else:
			self.ex.glReadPixels(x, y, w, h, fmt, kind, out)


class _Engine:
	"""One offscreen context, the cloud program, and the targets by size."""

	def __init__(self, surface=None):
		"""`surface`: a `QOffscreenSurface` made on the GUI thread, when the engine lives in a render thread (Qt wants the surface
		made there); None makes one here (the GUI thread)."""
		from PySide6.QtGui import QOffscreenSurface, QOpenGLContext, QSurfaceFormat
		from PySide6.QtOpenGL import QOpenGLShader, QOpenGLShaderProgram, QOpenGLVertexArrayObject
		fmt = QSurfaceFormat()
		fmt.setVersion(4, 1)
		fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
		self.context = QOpenGLContext()
		self.context.setFormat(fmt)
		self._held = False
		self._prev = None
		self._reported = set()
		if not self.context.create():
			raise RuntimeError('no OpenGL 4.1 context')
		if surface is None:
			surface = QOffscreenSurface()
			surface.setFormat(self.context.format())
			surface.create()
		self.surface = surface
		self.debug = 0
		self.current()
		self.gl = self.context.functions()
		self.ex = self.context.extraFunctions()
		self.native = _Native(self.context, self.gl, self.ex)
		got = self.context.format()
		info.clear()
		info.update({'vendor': self.gl.glGetString(GL_VENDOR), 'renderer': self.gl.glGetString(GL_RENDERER), 'version': self.gl.glGetString(GL_VERSION),
		             'format': f'{got.majorVersion()}.{got.minorVersion()} {got.profile().name}'})
		self.vao = QOpenGLVertexArrayObject()
		self.vao.create()
		self.program = QOpenGLShaderProgram()
		started = time.perf_counter()
		ok = self.program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, VERTEX)
		ok = ok and self.program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, shaderSource(_sourceText))
		compiled = time.perf_counter()
		if not ok or not self.program.link():
			raise RuntimeError(f'cloud shader: {self.program.log()}')
		linked = time.perf_counter()
		info['compile-ms'] = (compiled - started) * 1000
		info['link-ms'] = (linked - compiled) * 1000
		buffer = np.zeros(1, np.int32)
		self.gl.glGetIntegerv(GL_MAX_TEXTURE_SIZE, buffer)
		self.maxSize = int(buffer[0]) or 4096
		info['max-texture'] = self.maxSize
		software = any(word in f"{info['renderer']} {info['vendor']}".lower() for word in ('llvmpipe', 'software', 'softpipe', 'swrast'))
		log.warning(f"cloud sky GL: vendor {info['vendor']!r}, renderer {info['renderer']!r}, version {info['version']!r}, context {info['format']}, "
		            f"shader compile {info['compile-ms']:.0f} ms + link {info['link-ms']:.0f} ms, max texture {self.maxSize}"
		            + (' (a SOFTWARE renderer: expect it to be slow)' if software else ''))
		self.targets: dict = {}
		self.ground = None
		self.groundKey = None

	def current(self):
		"""Make the own context current, remembering the one that was, so `release` can give the window its own back."""
		from PySide6.QtGui import QOpenGLContext
		previous = QOpenGLContext.currentContext()
		if previous is not None and previous is not self.context:
			self._prev = (previous, previous.surface())
		elif previous is None:
			self._prev = None
		if not self.context.makeCurrent(self.surface):
			raise RuntimeError('cannot make the cloud GPU context current')
		self._held = True

	def release(self):
		if not self._held:
			return
		self._held = False
		prev, self._prev = self._prev, None
		try:
			if prev is not None and prev[1] is not None and prev[0].makeCurrent(prev[1]):
				return
		except Exception:  # noqa: BLE001 - the window's context is gone: nothing to hand back
			pass
		self.context.doneCurrent()

	def check(self, step: str) -> None:
		"""A GL error code after `step` is logged once per step (an error here is how a driver says it did not do what was asked)."""
		code = self.gl.glGetError()
		if code and step not in self._reported:
			self._reported.add(step)
			log.warning(f'cloud sky GL: error 0x{code:04X} after {step}')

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
			if not fbo.isValid():
				raise RuntimeError(f'cloud target {name} {w}x{h} is not a complete framebuffer')
			# A new target holds whatever the driver left in the memory: clear it before anything is blended onto it or read from it.
			fbo.bind()
			self.gl.glViewport(0, 0, w, h)
			self.gl.glDisable(GL_SCISSOR_TEST)
			self.gl.glClearColor(0.0, 0.0, 0.0, 0.0)
			self.gl.glClear(GL_COLOR_BUFFER_BIT)
			self.check(f'creating the {name} target')
		return fbo

	def uploadGround(self, image, key) -> None:
		"""The ground (premultiplied RGBA8888, top row first) as a texture, kept until `key` changes. The texture is made complete
		on purpose: one level, nearest filter, no mipmaps, base and max level 0, set when it is made (a driver that is strict about a
		texture it cannot sample answers zero, a black ground)."""
		from PySide6.QtGui import QImage
		from PySide6.QtOpenGL import QOpenGLTexture
		if key is not None and key == self.groundKey and self.ground is not None:
			return
		if image.format() != QImage.Format.Format_RGBA8888_Premultiplied:
			image = image.convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
		w, h = image.width(), image.height()
		pixels = np.ascontiguousarray(pixelsOf(image))
		texture = self.ground
		if texture is None or (texture.width(), texture.height()) != (w, h):
			if texture is not None:
				texture.destroy()
			texture = QOpenGLTexture(QOpenGLTexture.Target.Target2D)
			texture.setFormat(QOpenGLTexture.TextureFormat.RGBA8_UNorm)
			texture.setSize(w, h)
			texture.setMipLevels(1)
			texture.allocateStorage()
			texture.setMinificationFilter(QOpenGLTexture.Filter.Nearest)
			texture.setMagnificationFilter(QOpenGLTexture.Filter.Nearest)
			texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
			texture.setMipBaseLevel(0)
			texture.setMipMaxLevel(0)
			self.ground = texture
		texture.setData(QOpenGLTexture.PixelFormat.RGBA, QOpenGLTexture.PixelType.UInt8, pixels.tobytes())
		self.check('uploading the ground')
		self.groundKey = key

	def begin(self, fbo, scale: float, hasGround: bool, origin=(0.0, 0.0)) -> None:
		gl = self.gl
		p = self.program
		fbo.bind()
		gl.glViewport(0, 0, fbo.width(), fbo.height())
		p.bind()
		self.vao.bind()
		p.setUniformValue1f(p.uniformLocation('globalAlpha'), 1.0)
		gl.glUniform2f(p.uniformLocation('uView'), float(fbo.width()), float(fbo.height()))
		gl.glUniform2f(p.uniformLocation('uOrigin'), float(origin[0]), float(origin[1]))
		p.setUniformValue1f(p.uniformLocation('uScale'), float(scale))
		p.setUniformValue1i(p.uniformLocation('uHasGround'), int(hasGround))
		p.setUniformValue1i(p.uniformLocation('uDebug'), int(self.debug))
		gl.glActiveTexture(GL_TEXTURE0)
		if hasGround and self.ground is not None:
			gl.glBindTexture(GL_TEXTURE_2D, self.ground.textureId())
			for parameter, value in ((GL_TEXTURE_MIN_FILTER, GL_NEAREST), (GL_TEXTURE_MAG_FILTER, GL_NEAREST),
			                         (GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE), (GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE),
			                         (GL_TEXTURE_BASE_LEVEL, 0), (GL_TEXTURE_MAX_LEVEL, 0)):
				gl.glTexParameteri(GL_TEXTURE_2D, parameter, value)
		p.setUniformValue1i(p.uniformLocation('uGround'), 0)

	def data(self, data) -> None:
		gl = self.gl
		p = self.program
		for name, row in zip(('data1', 'data2', 'data3', 'data4'), data):
			gl.glUniform4f(p.uniformLocation(name), *[float(v) for v in row])

	def read(self, fbo, w: int, h: int) -> np.ndarray:
		out = np.zeros((h, w, 4), np.uint8)  # zeros, not empty: a read that fails must not show whatever the heap held
		fbo.bind()
		self.native.read(0, 0, w, h, GL_RGBA, GL_UNSIGNED_BYTE, out)
		self.check('reading the picture back')
		return np.ascontiguousarray(out[::-1])  # GL reads bottom row first


def available(surface=None) -> bool:
	"""Whether the GPU path is on and has a working context. Made on first ask, by the asking thread: the GUI thread, or a render
	thread that passes `surface` (a `QOffscreenSurface` made on the GUI thread). Only that thread may draw (`_here`)."""
	global _engine, _failed, _ownerThread
	if not enabled():
		return False
	if _engine is None:
		from PySide6.QtCore import QCoreApplication, QThread
		app = QCoreApplication.instance()
		if app is None or (surface is None and QThread.currentThread() is not app.thread()):
			return False
		started = time.perf_counter()
		try:
			_engine = _Engine(surface)
			_ownerThread = QThread.currentThread()
		except Exception:  # noqa: BLE001 - no GL 4.1 here, or the shader does not build: the layer draws its own clouds
			log.warning('cloud GPU: no OpenGL 4.1 context or the shader did not build, using the brush path', exc_info=True)
			_failed = True
			return False
		finally:
			if (engine := _engine) is not None:
				engine.release()
		slow('making the context and building the shader', started, 1000.0)
		if surface is None:
			app.aboutToQuit.connect(shutdown)
	return True


def shutdown() -> None:
	"""Free the GPU objects while their context is still current (Qt complains otherwise); on the engine's own thread."""
	global _engine, _ownerThread
	engine, _engine = _engine, None
	_ownerThread = None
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


_shutdown = shutdown


def reset() -> None:
	"""Forget a failure (a probe or a test runs several engines one after the other)."""
	global _failed
	_failed = False


def _guarded(work, *args):
	global _failed
	try:
		return work(*args)
	except Exception:  # noqa: BLE001 - a driver that will not do it: the layer draws its clouds the old way from now on
		log.warning('cloud pass on the GPU failed, using the brush path', exc_info=True)
		_failed = True
		return None
	finally:
		if _engine is not None:
			_engine.release()


def setGroundOnCpu(on: bool = True) -> None:
	"""Composite the clouds over the ground in numpy (the shader draws the clouds alone, premultiplied) instead of sampling the
	ground texture in the shader. The way out when the texture is the thing a driver gets wrong; the kept sky is dropped."""
	global _groundOnCpu
	if on != _groundOnCpu:
		_groundOnCpu = on
		if _engine is not None:
			_engine.targets = {k: v for k, v in _engine.targets.items() if not str(k[0]).startswith('sky')}


def groundOnCpu() -> bool:
	return _groundOnCpu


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


def _here() -> bool:
	"""The engine exists and this is the thread that made it (a GL context is used by one thread)."""
	from PySide6.QtCore import QThread
	return _engine is not None and QThread.currentThread() is _ownerThread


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
	if not _here():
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
	e.native.draw(GL_TRIANGLES, 0, 3)
	e.native.finish()
	mid = time.perf_counter()
	pixels = e.read(fbo, w, h)
	end = time.perf_counter()
	_note({'render': (mid - start) * 1000, 'readback': (end - mid) * 1000})
	return _image(pixels)


def dropSession(session) -> None:
	"""Free the sky target a window's session kept (`renderSky(..., session=)`)."""
	e = _engine
	if e is not None and _here():
		for key in [k for k in e.targets if k[0] == f'sky:{session}']:
			del e.targets[key]


def renderSky(w: int, h: int, data, ground, groundKey, alpha: float = 1.0, debug: int = 0, session=None):
	"""One cloud frame blended over the sky this context keeps: `alpha` 1 replaces it (a first frame, a new size, a big change
	of light), less is the lerp of `clouds-accumulate`. Returns the kept sky as an opaque premultiplied RGBA8888 `QImage` of
	`w` x `h` (top row first), or None to draw the plain ground. `ground` is required: the picture is ground plus clouds."""
	return _guarded(_renderSky, w, h, data, ground, groundKey, alpha, debug, session)


def _over(clouds: np.ndarray, ground) -> np.ndarray:
	"""Premultiplied clouds over an opaque ground, in integers: what the shader's last line does with a texture."""
	from PySide6.QtGui import QImage
	if ground.format() != QImage.Format.Format_RGBA8888_Premultiplied:
		ground = ground.convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
	g = pixelsOf(ground).astype(np.uint16)
	c = clouds.astype(np.uint16)
	out = np.empty_like(clouds)
	out[..., :3] = np.minimum(255, c[..., :3] + (g[..., :3] * (255 - c[..., 3:4]) + 127) // 255)
	out[..., 3] = 255
	return out


def _renderSky(w, h, data, ground, groundKey, alpha, debug=0, session=None):
	if not _here() or ground is None:
		return None
	e = _engine
	if w < 1 or h < 1 or max(w, h) > e.maxSize or (ground.width(), ground.height()) != (w, h):
		return None
	start = time.perf_counter()
	e.current()
	cpu = _groundOnCpu
	if not cpu:
		e.uploadGround(ground, groundKey)
	e.debug = int(debug)
	# One kept sky per window: another window's frame (another ground, maybe the same size) must not be blended into this one.
	name = 'sky' if session is None else f'sky:{session}'
	created = (name, w, h) not in e.targets
	fbo = e.target(name, w, h)
	e.begin(fbo, 1.0, not cpu)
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
	e.native.draw(GL_TRIANGLES, 0, 3)
	gl.glDisable(GL_BLEND)
	e.native.finish()
	e.check('drawing the sky')
	mid = time.perf_counter()
	pixels = e.read(fbo, w, h)
	e.debug = 0
	if cpu and not debug:
		pixels = _over(pixels, ground)
	end = time.perf_counter()
	_note({'render': (mid - start) * 1000, 'readback': (end - mid) * 1000})
	return _image(pixels)


def renderTrails(w: int, h: int, scale: float, segments, box=None):
	"""Contrail segments (mode 1) into a transparent premultiplied picture: `segments` is a list of `(data, half, (x0, y0, x1, y1))`,
	`data` the brush's four vec4 for the segment, `half` half its stroke width and the box its stroke covers, all in the window's
	logical pixels (`w` x `h`). Drawn in order, each over the last, as the brush strokes them. The picture is of the whole
	window at `scale` (`ceil(w * scale)` x `ceil(h * scale)`), or, with `box` = `(x, y, width, height)` in the same pixels, of that
	area alone (the trails usually cover a band: the picture, and the readback, are only as big as it). None to draw the old way."""
	return _guarded(_renderTrails, w, h, scale, segments, box)


def _renderTrails(w, h, scale, segments, box):
	if not _here():
		return None
	e = _engine
	bx, by, bw, bh = (0.0, 0.0, float(w), float(h)) if box is None else (float(box[0]), float(box[1]), float(box[2]), float(box[3]))
	pw, ph = max(1, -(-round(bw * scale * 1000) // 1000)), max(1, -(-round(bh * scale * 1000) // 1000))
	if max(pw, ph) > e.maxSize:
		return None
	start = time.perf_counter()
	e.current()
	fbo = e.target('trails', pw, ph)
	e.begin(fbo, scale, False, (bx, by))
	gl = e.gl
	gl.glDisable(GL_SCISSOR_TEST)
	gl.glClearColor(0.0, 0.0, 0.0, 0.0)
	gl.glClear(GL_COLOR_BUFFER_BIT)
	gl.glEnable(GL_BLEND)
	gl.glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA)
	gl.glEnable(GL_SCISSOR_TEST)
	half = e.program.uniformLocation('uHalf')
	for data, halfWidth, (x0, y0, x1, y1) in segments:
		mx, my = (halfWidth + 1.0) * scale + 2, (halfWidth + 1.0) * scale + 2  # the stroke's own width, plus a pixel or two
		left, right = max(0, int((min(x0, x1) - bx) * scale - mx)), min(pw, int((max(x0, x1) - bx) * scale + mx) + 1)
		top, bottom = max(0, int((min(y0, y1) - by) * scale - my)), min(ph, int((max(y0, y1) - by) * scale + my) + 1)
		if right <= left or bottom <= top:
			continue
		e.data(data)
		e.program.setUniformValue1f(half, float(halfWidth))
		gl.glScissor(left, ph - bottom, right - left, bottom - top)  # scissor is y up
		e.native.draw(GL_TRIANGLES, 0, 3)
	gl.glDisable(GL_SCISSOR_TEST)
	gl.glDisable(GL_BLEND)
	e.native.finish()
	mid = time.perf_counter()
	pixels = e.read(fbo, pw, ph)
	end = time.perf_counter()
	_note({'trails-render': (mid - start) * 1000, 'trails-readback': (end - mid) * 1000, 'segments': len(segments)})
	return _image(pixels)
