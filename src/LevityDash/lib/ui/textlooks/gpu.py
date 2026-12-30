"""The GPU (wgpu) side of the text looks, for `lookpicture` and the looks' `render_gpu`.

`wgpu` is optional (pip install wgpu): without it, or without an adapter, `available()` is False and every look draws on
the CPU as before. The engine is one device and queue for the whole process, used one picture at a time (`Engine.lock`),
and everything a picture needs is handed over as float textures and uniforms; the picture comes back as 8-bit
premultiplied RGBA, top row first, the same array the CPU `render` returns (`uint8 / 255`). A picture is one submit and
one wait; the wait does not hold the GIL.

Cloud (`cloud.py`) is the first look ported. What stays on the CPU for it, and why:

- the letters' outline and signed distance field (`Canvas.distance`, `stroke`, the local stroke width) and the list of
  billows (`cloud._balls`): shape work over the text, a seeded list of about a hundred spheres, not per pixel;
- the light sweep of the volume (`cloud._carry`) and the seen-alpha integral: numpy over slices, about 50 ms;
- the smooth 2-D noise fields (numpy's cubic spline with its zero-mean unit-spread normalisation): ~100 ms.

Everything per-voxel and per-pixel on a 6.7-million-voxel volume and a 0.4-million-pixel picture — the smooth union of
the billows, the three turbulence noises, the density, and the whole shading, wisp and colour chain — runs in WGSL here.
"""
from __future__ import annotations

import math
import threading
from typing import Optional

import numpy as np

__all__ = ['Engine', 'available', 'engine', 'render']

_logged = False
_engine: Optional['Engine'] = None
_failed = False
_engineLock = threading.Lock()


def _log(message: str) -> None:
	global _logged
	if not _logged:
		_logged = True
		try:
			import logging
			logging.getLogger('Levity.UI.Qt').getChild('Look').info(message)
		except Exception:  # noqa: BLE001 - a log line must never break a picture
			pass


def available() -> bool:
	"""True if wgpu is importable and an adapter answers; quietly False otherwise (and it is not asked again)."""
	global _failed
	if _failed:
		return False
	try:
		return engine() is not None
	except Exception:  # noqa: BLE001
		_failed = True
		return False


def engine() -> Optional['Engine']:
	"""The process's one GPU engine, made on first use; None if wgpu or an adapter is missing."""
	global _engine, _failed
	if _engine is not None:
		return _engine
	if _failed:
		return None
	with _engineLock:
		if _engine is not None:
			return _engine
		if _failed:
			return None
		try:
			_engine = Engine()
		except Exception as error:  # noqa: BLE001 - wgpu missing or no adapter: the CPU draws
			_failed = True
			_log(f'text looks on the GPU are not available ({type(error).__name__}: {error}); drawing them on the CPU')
			return None
		_log(f'text looks on the GPU: {_engine.description}')
		return _engine


_PROGRAMS: dict = {}

_VERTEX = """
@vertex fn vs(@builtin(vertex_index) i: u32) -> @builtin(position) vec4<f32> {
    let p = vec2<f32>(f32((i << 1u) & 2u), f32(i & 2u));
    return vec4<f32>(p * 2.0 - 1.0, 0.0, 1.0);
}
"""

#: A symmetric 1D gaussian along x or y, reflected at the edges like scipy's mode='reflect' (`gaussian_filter`),
#: or zero outside like mode='constant' when `dir.w` is 1.
_BLUR = """
struct U { size: vec4<f32>, dir: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var t0: texture_2d<f32>;
fn mirror(i0: i32, n: i32) -> i32 {
    if (n == 1) { return 0; }
    let period = 2 * n;
    var i = i0 % period;
    if (i < 0) { i += period; }
    return select(period - 1 - i, i, i < n);
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let w = i32(u.size.x);
    let h = i32(u.size.y);
    let sigma = u.dir.x;
    let r = i32(u.dir.y);
    let axis = i32(u.dir.z);
    let mode = i32(u.dir.w);
    var acc = vec4<f32>(0.0);
    var total = 0.0;
    for (var j = -r; j <= r; j++) {
        var q = p;
        var edge = false;
        if (axis == 0) { edge = (p.x + j < 0) || (p.x + j >= w); q.x = mirror(p.x + j, w); }
        else { edge = (p.y + j < 0) || (p.y + j >= h); q.y = mirror(p.y + j, h); }
        let weight = exp(-0.5 * f32(j * j) / (sigma * sigma));
        let sample = select(textureLoad(t0, q, 0), vec4<f32>(0.0), mode == 1 && edge);
        acc += weight * sample;
        total += weight;
    }
    return acc / total;
}
"""

#: The cloud's volume: the tube under the billows, the smooth union of the balls, three turbulence noises, and density.
_FIELD = """
struct U {
    a: vec4<f32>,   // sw, sh, nz, half
    b: vec4<f32>,   // u, k, big_text, puff
    c: vec4<f32>,   // grand, detail, softness, tiles_x
    d: vec4<f32>,   // cell swell, cell mid, cell grain, ball count
    e: vec4<f32>,   // swell grid nx, ny, nz, offset
    f: vec4<f32>,   // mid grid nx, ny, nz, offset
    g: vec4<f32>,   // grain grid nx, ny, nz, offset
};
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tSigned: texture_2d<f32>;
@group(0) @binding(2) var tLocal: texture_2d<f32>;
@group(0) @binding(3) var tLoose: texture_2d<f32>;
@group(0) @binding(4) var<storage, read> noise: array<f32>;
@group(0) @binding(5) var<storage, read> balls: array<vec4<f32>>;

fn gi(offset: f32, nx: i32, ny: i32, i: i32, j: i32, k: i32) -> f32 {
    return noise[u32(offset) + u32((k * ny + j) * nx + i)];
}
fn gridSample(offset: f32, nx: i32, ny: i32, nz: i32, coord: vec3<f32>) -> f32 {
    let lo = vec3<i32>(floor(coord));
    var t = coord - vec3<f32>(lo);
    t = t * t * (3.0 - 2.0 * t);
    var acc = 0.0;
    for (var k = 0; k < 2; k++) {
        for (var j = 0; j < 2; j++) {
            for (var i = 0; i < 2; i++) {
                let w = select(1.0 - t.x, t.x, i == 1) * select(1.0 - t.y, t.y, j == 1) * select(1.0 - t.z, t.z, k == 1);
                acc += w * gi(offset, nx, ny, clamp(lo.x + i, 0, nx - 1), clamp(lo.y + j, 0, ny - 1), clamp(lo.z + k, 0, nz - 1));
            }
        }
    }
    return acc * 1.7;
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) f32 {
    let sw = i32(u.a.x);
    let sh = i32(u.a.y);
    let nz = i32(u.a.z);
    let half = u.a.w;
    let tiles = i32(u.c.w);
    let px = vec2<i32>(fc.xy);
    let tx = px.x / sw;
    let ty = px.y / sh;
    let x = px.x % sw;
    let y = px.y % sh;
    let z = ty * tiles + tx;
    if (z >= nz) { return 0.0; }
    let u0 = u.b.x;
    let k = u.b.y;
    let bigText = u.b.z;
    let puff = u.b.w;
    let sSigned = textureLoad(tSigned, vec2<i32>(x, y), 0).r;
    let sLocal = textureLoad(tLocal, vec2<i32>(x, y), 0).r;
    let loose = textureLoad(tLoose, vec2<i32>(x, y), 0).r;
    let zs = f32(z) - half;
    let pull = sLocal * (0.07 + 0.1 * puff) * bigText;
    let inner = -sSigned - pull;
    let radius = max(sLocal - pull, 0.7);
    let side = max(radius - inner, 0.0);
    var field = sqrt(side * side + (zs / 0.85) * (zs / 0.85)) - radius;
    // the billows, in order, smooth-unioned in
    let count = u32(u.d.w);
    let boxPad = k + 0.045 * u0 + 1.0;
    for (var bi = 0u; bi < count; bi++) {
        let b = balls[bi];
        let box = b.w + boxPad;
        let dy = f32(y) - b.y;
        let dx = f32(x) - b.x;
        let dz = zs - b.z;
        if (abs(dy) > box || abs(dx) > box || abs(dz) > box) { continue; }
        let d = sqrt(dz * dz + dy * dy + dx * dx) - b.w;
        let hh = max(k - abs(field - d), 0.0);
        field = min(field, d) - hh * hh * (0.25 / k);
    }
    let cz = f32(z) / u.d.x + 1.0;
    let cy = f32(y) / u.d.x + 1.0;
    let cx = f32(x) / u.d.x + 1.0;
    let swell = gridSample(u.e.w, i32(u.e.x), i32(u.e.y), i32(u.e.z), vec3<f32>(cx, cy, cz));
    field += swell * ((0.008 + 0.006 * loose) * u0 * bigText);
    let mid = gridSample(u.f.w, i32(u.f.x), i32(u.f.y), i32(u.f.z), vec3<f32>(f32(x) / u.d.y + 1.0, f32(y) / u.d.y + 1.0, f32(z) / u.d.y + 1.0));
    field += mid * ((0.0035 + 0.007 * loose) * u0 * u.c.x * (0.4 + u.c.y));
    let grain = gridSample(u.g.w, i32(u.g.x), i32(u.g.y), i32(u.g.z), vec3<f32>(f32(x) / u.d.z + 1.0, f32(y) / u.d.z + 1.0, f32(z) / u.d.z + 1.0));
    field += grain * ((0.002 + 0.004 * loose) * u0 * u.c.x * (0.4 + u.c.y));
    var soft = max(u0 * (0.002 + 0.02 * u.c.z) * (1.0 + 2.6 * loose), 0.6) * (0.4 + 0.6 * bigText);
    var rho = clamp(0.5 - field / (2.0 * soft), 0.0, 1.0);
    rho = rho * rho * (3.0 - 2.0 * rho);
    return rho;
}
"""


_PROGRAMS['blur'] = _BLUR


class _Target:
	def __init__(self, texture, view, w, h, fmt):
		self.texture, self.view, self.w, self.h, self.fmt = texture, view, w, h, fmt


class Engine:
	"""One wgpu device, its cached pipelines and targets. One picture at a time (`lock`)."""

	def __init__(self):
		import wgpu
		self.wgpu = wgpu
		adapter = wgpu.gpu.request_adapter_sync(power_preference='high-performance')
		if adapter is None:
			raise RuntimeError('no wgpu adapter')
		self.adapter = adapter
		self.device = adapter.request_device_sync()
		self.queue = self.device.queue
		info = adapter.info
		self.description = f"{info.get('backend_type', '?')} {info.get('device', '?')}"
		self.lock = threading.RLock()
		self.pipelines: dict = {}
		self.targets: dict = {}
		self._keep: list = []

	# -- recording --

	def begin(self):
		return self.device.create_command_encoder()

	def submit(self, encoder) -> None:
		self.queue.submit([encoder.finish()])
		self._keep = []

	def pipeline(self, name: str, fmt: str = 'rgba32float'):
		key = (name, fmt)
		pipe = self.pipelines.get(key)
		if pipe is None:
			module = self.device.create_shader_module(label=name, code=_VERTEX + _PROGRAMS[name])
			pipe = self.pipelines[key] = self.device.create_render_pipeline(
				layout='auto', vertex={'module': module, 'entry_point': 'vs'},
				fragment={'module': module, 'entry_point': 'fs', 'targets': [{'format': fmt}]},
				primitive={'topology': 'triangle-list'})
		return pipe

	def target(self, name: str, w: int, h: int, fmt: str = 'rgba32float') -> _Target:
		key = (name, w, h, fmt)
		target = self.targets.get(key)
		if target is None:
			for old in [k for k in self.targets if k[0] == name]:
				del self.targets[old]
			usage = self.wgpu.TextureUsage
			texture = self.device.create_texture(size=(w, h, 1), format=fmt,
				usage=usage.RENDER_ATTACHMENT | usage.TEXTURE_BINDING | usage.COPY_SRC | usage.COPY_DST)
			target = self.targets[key] = _Target(texture, texture.create_view(), w, h, fmt)
		return target

	def upload(self, name: str, array: np.ndarray) -> _Target:
		"""A float32 H x W array as an r32float texture (kept by name, remade on a new size)."""
		usage = self.wgpu.TextureUsage
		h, w = array.shape[:2]
		key = (name, w, h, 'r32float')
		target = self.targets.get(key)
		if target is None:
			for old in [k for k in self.targets if k[0] == name]:
				del self.targets[old]
			texture = self.device.create_texture(size=(w, h, 1), format='r32float', usage=usage.TEXTURE_BINDING | usage.COPY_DST)
			target = self.targets[key] = _Target(texture, texture.create_view(), w, h, 'r32float')
		data = np.ascontiguousarray(array, np.float32)
		self.queue.write_texture({'texture': target.texture, 'mip_level': 0, 'origin': (0, 0, 0)}, data,
		                         {'offset': 0, 'bytes_per_row': w * 4, 'rows_per_image': h}, (w, h, 1))
		return target

	def upload_rgba(self, name: str, array: np.ndarray) -> _Target:
		"""A float32 H x W x 4 (or H x W x 3) array as an rgba32float texture (kept by name, remade on a new size)."""
		array = np.asarray(array, np.float32)
		h, w = array.shape[:2]
		if array.ndim == 2:
			array = np.repeat(array[..., None], 4, axis=-1)
		elif array.shape[2] == 3:
			array = np.concatenate((array, np.zeros((h, w, 1), np.float32)), -1)
		usage = self.wgpu.TextureUsage
		key = (name, w, h, 'rgba32float')
		target = self.targets.get(key)
		if target is None:
			for old in [k for k in self.targets if k[0] == name]:
				del self.targets[old]
			texture = self.device.create_texture(size=(w, h, 1), format='rgba32float', usage=usage.TEXTURE_BINDING | usage.COPY_DST)
			target = self.targets[key] = _Target(texture, texture.create_view(), w, h, 'rgba32float')
		data = np.ascontiguousarray(array, np.float32)
		self.queue.write_texture({'texture': target.texture, 'mip_level': 0, 'origin': (0, 0, 0)}, data,
		                         {'offset': 0, 'bytes_per_row': w * 16, 'rows_per_image': h}, (w, h, 1))
		return target

	def storage(self, array: np.ndarray):
		buf = self.device.create_buffer_with_data(data=np.ascontiguousarray(array, np.float32), usage=self.wgpu.BufferUsage.STORAGE)
		self._keep.append(buf)
		return buf

	def draw(self, encoder, program: str, target: _Target, textures=(), uniform: bytes = b'', storage=()):
		pipe = self.pipeline(program, target.fmt)
		ub = self.device.create_buffer_with_data(data=uniform, usage=self.wgpu.BufferUsage.UNIFORM)
		entries = [{'binding': 0, 'resource': {'buffer': ub, 'offset': 0, 'size': len(uniform)}}]
		for i, tex in enumerate(textures):
			entries.append({'binding': 1 + i, 'resource': tex.view if isinstance(tex, _Target) else tex})
		for j, buf in enumerate(storage):
			entries.append({'binding': 1 + len(textures) + j, 'resource': {'buffer': buf, 'offset': 0, 'size': buf.size}})
		group = self.device.create_bind_group(layout=pipe.get_bind_group_layout(0), entries=entries)
		self._keep += [ub, group]
		pass_ = encoder.begin_render_pass(color_attachments=[{
			'view': target.view, 'load_op': 'clear', 'store_op': 'store', 'clear_value': (0, 0, 0, 0)}])
		pass_.set_pipeline(pipe)
		pass_.set_bind_group(0, group)
		pass_.draw(3)
		pass_.end()

	def blur(self, encoder, src: _Target, name: str, sigma: float, constant: bool = False) -> _Target:
		"""Gaussian blur of a float RGBA texture (`scipy.ndimage.gaussian_filter` sigma, reflect edges; zero outside if `constant`), two passes."""
		r = int(4.0 * sigma + 0.5)
		if r <= 0 or sigma <= 0:
			return src
		w, h = src.w, src.h
		tmp = self.target(name + '~h', w, h)
		out = self.target(name, w, h)
		for axis, source, dest in ((0, src, tmp), (1, tmp, out)):
			data = np.array([w, h, 0, 0, sigma, float(r), float(axis), 1.0 if constant else 0.0], np.float32).tobytes()
			self.draw(encoder, 'blur', dest, textures=(source,), uniform=data)
		return out

	def read_r(self, encoder, target: _Target) -> np.ndarray:
		"""The red channel of an r32float target (H x W float32), after submitting what was recorded."""
		wgpu = self.wgpu
		w, h = target.w, target.h
		row = (w * 4 + 255) // 256 * 256
		buffer = self.device.create_buffer(size=row * h, usage=wgpu.BufferUsage.COPY_DST | wgpu.BufferUsage.MAP_READ)
		encoder.copy_texture_to_buffer({'texture': target.texture},
		                               {'buffer': buffer, 'offset': 0, 'bytes_per_row': row, 'rows_per_image': h}, (w, h, 1))
		self.submit(encoder)
		buffer.map_sync(wgpu.MapMode.READ)
		raw = np.frombuffer(buffer.read_mapped(copy=True), np.uint8)
		buffer.unmap()
		return np.ascontiguousarray(raw.reshape(h, row)[:, :w * 4].view(np.float32).reshape(h, w))

	def read_rgba(self, encoder, target: _Target) -> np.ndarray:
		"""An rgba32float target as H x W x 4 float32, top row first, after submitting what was recorded."""
		wgpu = self.wgpu
		w, h = target.w, target.h
		row = (w * 16 + 255) // 256 * 256
		buffer = self.device.create_buffer(size=row * h, usage=wgpu.BufferUsage.COPY_DST | wgpu.BufferUsage.MAP_READ)
		encoder.copy_texture_to_buffer({'texture': target.texture},
		                               {'buffer': buffer, 'offset': 0, 'bytes_per_row': row, 'rows_per_image': h}, (w, h, 1))
		self.submit(encoder)
		buffer.map_sync(wgpu.MapMode.READ)
		raw = np.frombuffer(buffer.read_mapped(copy=True), np.uint8)
		buffer.unmap()
		return np.ascontiguousarray(raw.reshape(h, row)[:, :w * 16].view(np.float32).reshape(h, w, 4))

	def read8(self, encoder, target: _Target) -> np.ndarray:
		"""An rgba8unorm target as H x W x 4 uint8, top row first, after submitting what was recorded."""
		wgpu = self.wgpu
		w, h = target.w, target.h
		row = (w * 4 + 255) // 256 * 256
		buffer = self.device.create_buffer(size=row * h, usage=wgpu.BufferUsage.COPY_DST | wgpu.BufferUsage.MAP_READ)
		encoder.copy_texture_to_buffer({'texture': target.texture},
		                               {'buffer': buffer, 'offset': 0, 'bytes_per_row': row, 'rows_per_image': h}, (w, h, 1))
		self.submit(encoder)
		buffer.map_sync(wgpu.MapMode.READ)
		raw = np.frombuffer(buffer.read_mapped(copy=True), np.uint8)
		buffer.unmap()
		return np.ascontiguousarray(raw.reshape(h, row)[:, :w * 4].reshape(h, w, 4))


def _u(*values) -> bytes:
	out = list(values)
	while len(out) % 4:
		out.append(0.0)
	return np.array(out, np.float32).tobytes()


def _atlas_shape(sw: int, sh: int, nz: int):
	tiles = max(1, int(math.ceil(math.sqrt(nz))))
	while tiles > 1 and (nz + tiles - 1) // tiles * sh > 8192:
		tiles += 1
	rows = (nz + tiles - 1) // tiles
	return tiles, rows * sh, tiles * sw
