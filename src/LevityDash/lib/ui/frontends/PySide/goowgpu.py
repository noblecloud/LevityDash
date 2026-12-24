"""The goo's GPU passes on wgpu (Metal on a Mac, Vulkan or D3D12 elsewhere), for `googpu.py`.

`googpu.py` wrote every per-pixel step of the `field` model as an OpenGL 4.1 fragment pass in a context of its own.
Apple's OpenGL compiled the cloud shader for over a minute on the wall display and has to be driven from the GUI
thread, so this is the same passes in WGSL on `wgpu` (the `wgpu` Python package, wheels for macOS Intel included):
Metal there, no OpenGL, and any thread may use it (one at a time: `Engine.lock`).

The engine has the same small interface as `googpu._Engine` (`target`, `upload`, `run`, `distance`, `conv`,
`gaussian`, `output`) so `googpu._render` drives either. All passes are recorded into one command buffer and
submitted by `read` (the picture comes back as 8-bit premultiplied RGBA), so a whole goo is one submit and one wait;
the wait does not hold the GIL.

Pixels are addressed by row, as the CPU path does: row 0 is the first row of the array, `@builtin(position)` is
the pixel's centre, and every texture is read with `textureLoad` (no filtering on 32-bit floats; the shadow's one
bilinear read is done by hand).
"""
from __future__ import annotations

import math
import os
import time
import threading
from typing import Optional

import numpy as np

__all__ = ['Engine', 'TooBig', 'MAXTAPS', 'available']

#: A gaussian of sigma 63 px: the longest kernel one pass takes (the CPU makes anything wider).
MAXTAPS = 2047

_F32 = 'rgba32float'
_U8 = 'rgba8unorm'


class TooBig(Exception):
	"""A look past what one pass can do (a blur wider than MAXTAPS): the CPU makes it."""


class Ints(tuple):
	"""Uniform values that are integers (a plain tuple is a float vector)."""


def available() -> bool:
	try:
		import wgpu  # noqa: F401
		return True
	except Exception:  # noqa: BLE001
		return False


VERTEX = """
@vertex fn vs(@builtin(vertex_index) i: u32) -> @builtin(position) vec4<f32> {
    let p = vec2<f32>(f32((i << 1u) & 2u), f32(i & 2u));
    return vec4<f32>(p * 2.0 - 1.0, 0.0, 1.0);
}
"""

# Every pass reads `u` (8 ints, 24 floats) and up to four textures `t0..t3`; the conv pass also reads `taps`.
# A pass names what it uses at the top of `main`, so the uniform slots stay readable: iv[k].xyzw, fv[k].xyzw.
_HEAD = """
struct U { iv: array<vec4<i32>, 2>, fv: array<vec4<f32>, 6> };
@group(0) @binding(0) var<uniform> u: U;
"""

_DIST = """
fn seedDist(t: texture_2d<f32>, p: vec2<i32>) -> f32 {
    let s = textureLoad(t, p, 0).xy;
    return select(length(s - vec2<f32>(p)), 1e4, s.x < 0.0);   // no seed in reach: far (bigger than any picture)
}
"""

SEED = """
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let isMatch = u.iv[0].x;
    let invert = u.iv[0].y;
    let target_ = u.fv[0].x;
    let v = textureLoad(t0, p, 0).r;
    var hit = select(v > 0.5, abs(v - target_) < 0.5, isMatch == 1);
    if (invert == 1) { hit = !hit; }
    return select(vec4<f32>(-1.0), vec4<f32>(vec2<f32>(p), 0.0, 0.0), hit);
}
"""

JFA = """
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let step = u.iv[0].x;
    let r = u.iv[1];   // x0 y0 x1 y1 (exclusive): only seeds read inside it
    var best = vec2<f32>(-1.0);
    var bestD = 1e30;
    for (var dy = -1; dy <= 1; dy++) {
        for (var dx = -1; dx <= 1; dx++) {
            let q = p + vec2<i32>(dx, dy) * step;
            if (q.x < r.x || q.y < r.y || q.x >= r.z || q.y >= r.w) { continue; }
            let s = textureLoad(t0, q, 0).xy;
            if (s.x < 0.0) { continue; }
            let d = s - vec2<f32>(p);
            let dd = dot(d, d);
            if (dd < bestD) { bestD = dd; best = s; }
        }
    }
    return vec4<f32>(best, 0.0, 0.0);
}
"""

# t0 mask, t1 seeds of the inside, t2 seeds of the outside
SIGNED = _DIST + """
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let keep = u.iv[0].x;   // the block is read, so the pipeline's layout keeps its binding
    let inside = textureLoad(t0, p, 0).r > 0.5;
    let d = select(seedDist(t1, p) - 0.5, 0.5 - seedDist(t2, p), inside);
    return vec4<f32>(d, 0.0, 0.0, 0.0);
}
"""

# t0 total, t1 nearest, t2 parts, t3 seeds of this part; fv[0].x target, fv[0].y k
ACCUM = _DIST + """
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let target_ = u.fv[0].x;
    let k = u.fv[0].y;
    let total = textureLoad(t0, p, 0).r;
    let nearest = textureLoad(t1, p, 0).r;
    let id = textureLoad(t2, p, 0).r;
    var term = 1.0;   // inside the part: its own distance is the nearest
    if (abs(id - target_) >= 0.5) {
        let d = seedDist(t3, p) - 0.5;
        term = exp(-clamp(d - nearest, 0.0, 40.0 * k) / k);
    }
    return vec4<f32>(total + term, 0.0, 0.0, 0.0);
}
"""

# t0 nearest, t1 total; fv[0].x k
SDF = """
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let k = u.fv[0].x;
    let t = textureLoad(t1, p, 0).r;
    return vec4<f32>(textureLoad(t0, p, 0).r - k * log(max(t, 1.0)), 0.0, 0.0, 0.0);
}
"""

# A symmetric 1D kernel (`taps`, 2r+1 of them) along x or y. mode 0: mirrored at the edge like scipy's 'reflect'; 1: zero
# outside. All four channels. iv[0] = (r, axis, mode), iv[1].xy = size.
CONV = """
fn mirror(i0: i32, n: i32) -> i32 {
    if (n == 1) { return 0; }
    let period = 2 * n;
    var i = i0 % period;
    if (i < 0) { i += period; }
    return select(period - 1 - i, i, i < n);
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let r = u.iv[0].x;
    let axis = u.iv[0].y;
    let mode = u.iv[0].z;
    let size = u.iv[1].xy;
    let n = select(size.y, size.x, axis == 0);
    var acc = vec4<f32>(0.0);
    for (var j = -r; j <= r; j++) {
        var q = p;
        var c = select(p.y, p.x, axis == 0) + j;
        if (c < 0 || c >= n) {
            if (mode == 1) { continue; }
            c = mirror(c, n);
        }
        if (axis == 0) { q.x = c; } else { q.y = c; }
        acc += taps[j + r] * textureLoad(t0, q, 0);
    }
    return acc;
}
"""

# The field grown out (blob) and the eroded core grown back (opened); (blob, opened). t0 sdf; fv[0] = (erode, grow)
BLOB = """
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let sdf = textureLoad(t0, vec2<i32>(fc.xy), 0).r;
    let opened = clamp(0.5 - (sdf - u.fv[0].x), 0.0, 1.0);
    let blob = clamp(0.5 - (sdf - u.fv[0].y), 0.0, 1.0);
    return vec4<f32>(max(blob, opened), opened, 0.0, 0.0);
}
"""

# The softened blob cut (iv[0].x = 1: (v - low) / range) or kept (0), never under the core. t0 soft, t1 blob; fv[0] = (low, range)
FINISH = """
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    var v = textureLoad(t0, p, 0).r;
    let core = textureLoad(t1, p, 0).g;
    if (u.iv[0].x == 1) { v = clamp((v - u.fv[0].x) / u.fv[0].y, 0.0, 1.0); }
    return vec4<f32>(max(v, core), core, 0.0, 0.0);
}
"""

# The dome's height from each pixel's depth into the blob. t0 blob, t1 seeds of 'blob <= 0.5'; fv[0] = (dome, relief)
DOME = _DIST + """
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let dome = u.fv[0].x;
    let relief = u.fv[0].y;
    let b = textureLoad(t0, p, 0).r;
    let inside = select(0.0, seedDist(t1, p), b > 0.5) + clamp(b - 0.5, -0.5, 0.5);
    let w = clamp(inside / dome, 0.0, 1.0);
    let v = 1.0 - w;
    return vec4<f32>(relief * dome * sqrt(clamp(1.0 - v * v, 0.0, 1.0)), 0.0, 0.0, 0.0);
}
"""

# The shadow's strength before its blur, at the picture's own size: the blob moved by the shift and averaged over each
# ss x ss block. t0 blob; iv[0] = (shift.xy, size.xy), iv[1].x = ss
DOWN = """
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let o = vec2<i32>(fc.xy);
    let shift = u.iv[0].xy;
    let size = u.iv[0].zw;
    let ss = u.iv[1].x;
    var acc = 0.0;
    for (var dy = 0; dy < ss; dy++) {
        for (var dx = 0; dx < ss; dx++) {
            let q = o * ss + vec2<i32>(dx, dy) - shift;
            if (q.x >= 0 && q.y >= 0 && q.x < size.x && q.y < size.y) { acc += textureLoad(t0, q, 0).r; }
        }
    }
    return vec4<f32>(acc / f32(ss * ss), 0.0, 0.0, 0.0);
}
"""

# The three blurred layers of a cast shadow (lib/shadowstack.py) laid over each other. t0 near, t1 middle, t2 far;
# fv[0].xyz = how dark each is
STACK = """
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let dark = vec3<f32>(textureLoad(t0, p, 0).r, textureLoad(t1, p, 0).r, textureLoad(t2, p, 0).r);
    let through = vec3<f32>(1.0) - clamp(dark, vec3<f32>(0.0), vec3<f32>(1.0)) * u.fv[0].xyz;
    return vec4<f32>(1.0 - through.x * through.y * through.z, 0.0, 0.0, 0.0);
}
"""

# Light, compose and the supersample average, into the 8-bit picture. The lighting is goo_shade in lib/native/kernels.c,
# line for line; the compose is `_gooCompose`. t0 blob, t1 height, t2 shadow strength (at the output size).
# iv[0] = (size.xy, ss, surface), iv[1].x = shadow; fv: [0] ink.rgb + mix, [1] light xyz + amount, [2] dark gloss shine rim,
# [3] tone.rgb + castScale, [4] tint.rgb + alpha, [5] shadow colour
COMPOSE = """
fn zf(q: vec2<i32>) -> f32 { return textureLoad(t1, q, 0).r; }
fn castAt(q: vec2<i32>, ss: i32) -> f32 {
    let cs = vec2<i32>(textureDimensions(t2));
    let pos = (vec2<f32>(q) + 0.5) / f32(ss) - 0.5;
    let f = floor(pos);
    let fr = pos - f;
    let i0 = clamp(vec2<i32>(f), vec2<i32>(0), cs - vec2<i32>(1));
    let i1 = clamp(vec2<i32>(f) + vec2<i32>(1), vec2<i32>(0), cs - vec2<i32>(1));
    let a = mix(textureLoad(t2, vec2<i32>(i0.x, i0.y), 0).r, textureLoad(t2, vec2<i32>(i1.x, i0.y), 0).r, fr.x);
    let b = mix(textureLoad(t2, vec2<i32>(i0.x, i1.y), 0).r, textureLoad(t2, vec2<i32>(i1.x, i1.y), 0).r, fr.x);
    return mix(a, b, fr.y);
}
fn lit(q: vec2<i32>) -> vec3<f32> {
    let size = u.iv[0].xy;
    let ink = u.fv[0].xyz;
    if (u.iv[0].w == 0) { return ink; }
    let uMix = u.fv[0].w;
    let L = u.fv[1].xyz;
    let amount = u.fv[1].w;
    let look = u.fv[2];
    let tone = u.fv[3].xyz;
    let tint = u.fv[4].xyz;
    var gx = 0.0;
    var gy = 0.0;
    if (size.x >= 2) {
        if (q.x == 0) { gx = zf(q + vec2<i32>(1, 0)) - zf(q); }
        else if (q.x == size.x - 1) { gx = zf(q) - zf(q - vec2<i32>(1, 0)); }
        else { gx = (zf(q + vec2<i32>(1, 0)) - zf(q - vec2<i32>(1, 0))) * 0.5; }
    }
    if (size.y >= 2) {
        if (q.y == 0) { gy = zf(q + vec2<i32>(0, 1)) - zf(q); }
        else if (q.y == size.y - 1) { gy = zf(q) - zf(q - vec2<i32>(0, 1)); }
        else { gy = (zf(q + vec2<i32>(0, 1)) - zf(q - vec2<i32>(0, 1))) * 0.5; }
    }
    let norm = sqrt(gx * gx + gy * gy + 1.0);
    let n = vec3<f32>(-gx / norm, -gy / norm, 1.0 / norm);
    let shade = dot(n, L) - L.z;
    let litv = clamp(shade / max(1e-3, 1.0 - L.z), 0.0, 1.0) * amount;
    let dark = clamp(-shade / (L.z + 0.35), 0.0, 1.0) * look.x;
    let keep = vec3<f32>(1.0 - uMix) + uMix * tint;
    var v = ink * keep;
    v = v + (tint - v) * (0.6 * litv);
    v = v + (tone - v) * (0.85 * dark);
    if (look.y > 0.0) {
        let h = vec3<f32>(L.x, L.y, L.z + 1.0);
        let nh = clamp(dot(n, h) / length(h), 0.0, 1.0);
        let power = 4.0 + 300.0 * look.z * look.z;
        var spec = 0.0;
        if (nh > 0.0) { spec = clamp(look.y * (0.5 + 0.5 * look.z) * pow(nh, power), 0.0, 1.0); }
        v = v + (tint - v) * spec;
    }
    if (look.w > 0.0) {
        let f = 1.0 - n.z;
        v = v + (tint - v) * clamp(look.w * f * f * f, 0.0, 1.0);
    }
    return clamp(v, vec3<f32>(0.0), vec3<f32>(1.0));
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let o = vec2<i32>(fc.xy);
    let ss = u.iv[0].z;
    let shadow = u.iv[1].x;
    let castScale = u.fv[3].w;
    let alpha = u.fv[4].w;
    let sc = u.fv[5].xyz;
    var acc = vec4<f32>(0.0);
    for (var dy = 0; dy < ss; dy++) {
        for (var dx = 0; dx < ss; dx++) {
            let q = o * ss + vec2<i32>(dx, dy);
            let b = textureLoad(t0, q, 0).r;
            var s = 0.0;
            if (shadow == 1) { s = castAt(q, ss) * castScale; }
            let inv = 1.0 - b;
            let c = lit(q);
            acc += vec4<f32>(c * b + sc * s * inv, b + s * inv) * alpha;
        }
    }
    return clamp(acc / f32(ss * ss), vec4<f32>(0.0), vec4<f32>(1.0));
}
"""

# name: (source, textures, format, taps)
_PASSES = {
	'seed': (SEED, 1, _F32, False), 'jfa': (JFA, 1, _F32, False), 'signed': (SIGNED, 3, _F32, False),
	'accum': (ACCUM, 4, _F32, False), 'sdf': (SDF, 2, _F32, False), 'conv': (CONV, 1, _F32, True),
	'blob': (BLOB, 1, _F32, False), 'finish': (FINISH, 2, _F32, False), 'dome': (DOME, 2, _F32, False),
	'down': (DOWN, 1, _F32, False), 'stack': (STACK, 3, _F32, False), 'compose': (COMPOSE, 3, _U8, False),
}


def _source(body: str, textures: int, taps: bool) -> str:
	head = _HEAD
	for i in range(textures):
		head += f'@group(0) @binding({1 + i}) var t{i}: texture_2d<f32>;\n'
	if taps:
		head += '@group(0) @binding(5) var<storage, read> taps: array<f32>;\n'
	return head + body + VERTEX


class Engine:
	"""One wgpu device, its pipelines, and float targets by name and size. One thread at a time (`lock`)."""

	def __init__(self, power: Optional[str] = None):
		import wgpu
		self.wgpu = wgpu
		power = power or os.environ.get('LEVITY_GOO_GPU_POWER', '') or 'high-performance'
		if power in ('low', 'low-power'):
			power = 'low-power'
		adapter = wgpu.gpu.request_adapter_sync(power_preference=power)
		if adapter is None:
			raise RuntimeError('no wgpu adapter')
		self.adapter = adapter
		try:
			info = adapter.info
			print(f"goo wgpu adapter: {info.get('backend_type')} {info.get('device')} ({wgpu.__version__})", flush=True)
		except Exception:
			pass
		limits = {}
		have = adapter.limits
		for key in ('max_storage_buffer_binding_size', 'max_texture_dimension_2d'):
			if key in have:
				limits[key] = have[key]
		self.device = adapter.request_device_sync(required_limits=limits)
		self.queue = self.device.queue
		self.lock = threading.RLock()
		self.stats = self.newStats()
		self.pipelines: dict = {}
		self.targets: dict = {}
		self.uploads: dict = {}
		self.outputs: dict = {}
		self.kernels: dict = {}
		self.encoder = None
		self._temporary: list = []
		info = adapter.info
		self.description = f"{info.get('backend_type', '?')} {info.get('device', '?')}"

	# -- recording --

	def begin(self) -> None:
		self.lock.acquire()
		self.encoder = self.device.create_command_encoder()
		self._temporary = []

	def end(self) -> None:
		"""Drop what was recorded (an error half way) and let go of the engine."""
		self.encoder = None
		self._temporary = []
		self.lock.release()

	def submit(self) -> None:
		self.queue.submit([self.encoder.finish()])
		self.encoder = self.device.create_command_encoder()
		self._temporary = []

	def _pipeline(self, name: str):
		pipe = self.pipelines.get(name)
		if pipe is None:
			body, textures, fmt, taps = _PASSES[name]
			module = self.device.create_shader_module(code=_source(body, textures, taps))
			pipe = self.pipelines[name] = self.device.create_render_pipeline(
				layout='auto',
				vertex={'module': module, 'entry_point': 'vs'},
				fragment={'module': module, 'entry_point': 'fs', 'targets': [{'format': fmt}]},
				primitive={'topology': 'triangle-list'},
			)
		return pipe

	# -- resources --

	def _texture(self, w: int, h: int, fmt: str):
		wgpu = self.wgpu
		usage = wgpu.TextureUsage.RENDER_ATTACHMENT | wgpu.TextureUsage.TEXTURE_BINDING | wgpu.TextureUsage.COPY_SRC | wgpu.TextureUsage.COPY_DST
		texture = self.device.create_texture(size=(w, h, 1), format=fmt, usage=usage)
		return _Target(texture, texture.create_view(), w, h)

	def target(self, name: str, w: int, h: int):
		"""A float RGBA target by name and size (reallocated on a new size)."""
		key = (name, w, h)
		target = self.targets.get(key)
		if target is None:
			for old in [k for k in self.targets if k[0] == name]:
				del self.targets[old]
			target = self.targets[key] = self._texture(w, h, _F32)
		return target

	def upload(self, name: str, array: np.ndarray):
		"""A float32 H x W array as a single-channel float texture (kept by name, reallocated on a new size)."""
		wgpu = self.wgpu
		h, w = array.shape
		target = self.uploads.get(name)
		if target is None or (target.w, target.h) != (w, h):
			usage = wgpu.TextureUsage.TEXTURE_BINDING | wgpu.TextureUsage.COPY_DST
			texture = self.device.create_texture(size=(w, h, 1), format='r32float', usage=usage)
			target = self.uploads[name] = _Target(texture, texture.create_view(), w, h)
		data = np.ascontiguousarray(array, np.float32)
		self.queue.write_texture({'texture': target.texture, 'mip_level': 0, 'origin': (0, 0, 0)}, data,
		                         {'offset': 0, 'bytes_per_row': w * 4, 'rows_per_image': h}, (w, h, 1))
		return target

	def output(self, w: int, h: int):
		target = self.outputs.get((w, h))
		if target is None:
			self.outputs.clear()
			target = self.outputs[(w, h)] = self._texture(w, h, _U8)
		return target

	def tex(self, target):
		return target

	def clear(self, target) -> None:
		with_pass = self.encoder.begin_render_pass(color_attachments=[{
			'view': target.view, 'load_op': 'clear', 'store_op': 'store', 'clear_value': (0, 0, 0, 0)}])
		with_pass.end()

	def copy(self, source, target) -> None:
		self.encoder.copy_texture_to_texture({'texture': source.texture}, {'texture': target.texture}, (source.w, source.h, 1))

	# -- passes --

	def run(self, program: str, target, textures: dict, uniforms: dict, rect=None, linear=()):
		"""Draw `program` over `target` (or only `rect`, x0 y0 x1 y1). `textures` is {name: texture} in the shader's order;
		`uniforms` are the pass's numbers in the order its slots expect (`_pack`)."""
		wgpu = self.wgpu
		_t0 = time.perf_counter()
		try:
			return self._run(program, target, textures, uniforms, rect, linear)
		finally:
			self.stats['encode'] += time.perf_counter() - _t0
			self.stats['passes'] += 1
			self.stats.setdefault('by', {}).setdefault(program, 0)
			self.stats['by'][program] += 1

	def _run(self, program, target, textures, uniforms, rect=None, linear=()):
		wgpu = self.wgpu
		pipe = self._pipeline(program)
		taps = uniforms.pop('taps', None) if isinstance(uniforms, dict) else None
		data = _pack(program, uniforms)
		buffer = self.device.create_buffer_with_data(data=data, usage=wgpu.BufferUsage.UNIFORM)
		entries = [{'binding': 0, 'resource': {'buffer': buffer, 'offset': 0, 'size': len(data)}}]
		for i, texture in enumerate(textures.values()):
			entries.append({'binding': 1 + i, 'resource': texture.view})
		if taps is not None:
			tapBuffer = self.device.create_buffer_with_data(data=np.ascontiguousarray(taps, np.float32), usage=wgpu.BufferUsage.STORAGE)
			entries.append({'binding': 5, 'resource': {'buffer': tapBuffer, 'offset': 0, 'size': tapBuffer.size}})
			self._temporary.append(tapBuffer)
		group = self.device.create_bind_group(layout=pipe.get_bind_group_layout(0), entries=entries)
		self._temporary += [buffer, group]
		draw = self.encoder.begin_render_pass(color_attachments=[{'view': target.view, 'load_op': 'load', 'store_op': 'store'}])
		draw.set_pipeline(pipe)
		draw.set_bind_group(0, group)
		if rect is not None:
			draw.set_scissor_rect(int(rect[0]), int(rect[1]), int(rect[2] - rect[0]), int(rect[3] - rect[1]))
		draw.draw(3)
		draw.end()

	def distance(self, name: str, source, W: int, H: int, match: bool = False, target: float = 0.0, invert: bool = False,
	             rect=None, reach: Optional[float] = None):
		"""Jump-flood seeds for the pixels of `source` that pass the test; the nearest-seed map of `name`."""
		rect = rect or (0, 0, W, H)
		a, b = self.target(name, W, H), self.target(name + '~', W, H)
		self.run('seed', a, {'t0': source}, {'iv': (int(match), int(invert)), 'fv': (float(target),)}, rect)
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
			self.run('jfa', b, {'t0': a}, {'iv': (step, 0, 0, 0, *rect)}, rect)
			a, b = b, a
		return a

	def conv(self, name: str, source, W: int, H: int, taps: np.ndarray, axis: int, mode: int):
		taps = np.asarray(taps, np.float32)
		if taps.size > MAXTAPS:
			raise TooBig(f'{taps.size} taps')
		out = self.target(name, W, H)
		self.run('conv', out, {'t0': source}, {'iv': ((len(taps) - 1) // 2, axis, mode, 0, W, H), 'taps': taps})
		return out

	def gaussian(self, name: str, source, W: int, H: int, sigma: float, mode: int = 0):
		r = int(4.0 * sigma + 0.5)
		x = np.arange(-r, r + 1, dtype=np.float64)
		k = np.exp(-0.5 * x * x / (sigma * sigma))
		k = (k / k.sum()).astype(np.float32)
		first = self.conv(name + '-y', source, W, H, k, 1, mode)
		return self.conv(name + '-x', first, W, H, k, 0, mode)

	def read(self, target) -> np.ndarray:
		"""The 8-bit RGBA picture of `target` (H x W x 4), after submitting everything recorded."""
		wgpu = self.wgpu
		w, h = target.w, target.h
		row = (w * 4 + 255) // 256 * 256
		buffer = self.device.create_buffer(size=row * h, usage=wgpu.BufferUsage.COPY_DST | wgpu.BufferUsage.MAP_READ)
		self.encoder.copy_texture_to_buffer({'texture': target.texture},
		                                    {'buffer': buffer, 'offset': 0, 'bytes_per_row': row, 'rows_per_image': h}, (w, h, 1))
		_t0 = time.perf_counter()
		self.submit()
		buffer.map_sync(wgpu.MapMode.READ)
		raw = np.frombuffer(buffer.read_mapped(copy=True), np.uint8)
		buffer.unmap()
		self.stats['wait'] += time.perf_counter() - _t0
		return np.ascontiguousarray(raw.reshape(h, row)[:, :w * 4].reshape(h, w, 4))

	def read_float(self, target) -> np.ndarray:
		"""The red channel of a float target (H x W float32), after submitting everything recorded."""
		wgpu = self.wgpu
		w, h = target.w, target.h
		row = (w * 16 + 255) // 256 * 256
		buffer = self.device.create_buffer(size=row * h, usage=wgpu.BufferUsage.COPY_DST | wgpu.BufferUsage.MAP_READ)
		self.encoder.copy_texture_to_buffer({'texture': target.texture},
		                                    {'buffer': buffer, 'offset': 0, 'bytes_per_row': row, 'rows_per_image': h}, (w, h, 1))
		_t0 = time.perf_counter()
		self.submit()
		buffer.map_sync(wgpu.MapMode.READ)
		raw = np.frombuffer(buffer.read_mapped(copy=True), np.uint8)
		buffer.unmap()
		self.stats['wait'] += time.perf_counter() - _t0
		return np.ascontiguousarray(raw.reshape(h, row)[:, :w * 16].view(np.float32).reshape(h, w, 4)[..., 0])

	@staticmethod
	def newStats() -> dict:
		return {'encode': 0.0, 'wait': 0.0, 'passes': 0}

	def close(self) -> None:
		with self.lock:
			self.targets.clear()
			self.uploads.clear()
			self.outputs.clear()
			self.pipelines.clear()


class _Target:
	def __init__(self, texture, view, w: int, h: int):
		self.texture, self.view, self.w, self.h = texture, view, w, h


# The named uniforms `googpu._render` passes (the OpenGL engine's names), laid into the shared block in order: a vector
# takes as many slots as it has components, None skips one. ints fill iv[0].xyzw then iv[1].xyzw, floats fv[0..5].
_LAYOUT = {
	'seed': (('uMatch', 'uInvert'), ('uTarget',)),
	'signed': ((), ()),
	'accum': ((), ('uTarget', 'uK')),
	'sdf': ((), ('uK',)),
	'blob': ((), ('uErode', 'uGrow')),
	'finish': (('uCut',), ('uLow', 'uRange')),
	'dome': ((), ('uDome', 'uRelief')),
	'down': (('uShift', 'uSize', 'uSS'), ()),
	'stack': ((), ('uWeights',)),
	'compose': (('uSize', 'uSS', 'uSurface', 'uShadow'),
	            ('uInk', 'uMix', 'uLight', 'uLook', 'uTone', 'uCastScale', 'uTint', 'uAlpha', 'uShadowColour')),
}


def _flat(names, values) -> list:
	out = []
	for name in names:
		value = values[name]
		out.extend(value if isinstance(value, (tuple, list)) else [value])
	return out


def _pack(program: str, uniforms: dict) -> bytes:
	"""`uniforms` = {'iv': ints (up to 8), 'fv': floats (up to 24)} or the named ones of `_LAYOUT`, laid into the shared block."""
	if 'iv' in uniforms or 'fv' in uniforms:
		iv, fv = uniforms.get('iv', ()), uniforms.get('fv', ())
	else:
		ints, floats = _LAYOUT[program]
		iv, fv = _flat(ints, uniforms), _flat(floats, uniforms)
	ia = np.zeros(8, np.int32)
	fa = np.zeros(24, np.float32)
	ia[:len(iv)] = [int(v) for v in iv]
	fa[:len(fv)] = [float(v) for v in fv]
	return ia.tobytes() + fa.tobytes()
