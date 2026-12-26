"""The slab wall on the GPU: the approved page's WebGL2 shader, written again in WGSL on `wgpu`. Qt-free.

The passes are the page's: the ground and the light go to linear light, each is halved into a mip chain, the ground
is blurred at 30 design units and the light at 7, 26 and 105 (each on the level that leaves a sigma of 3 to 6
texels, so a wide blur costs no more than a narrow one), then one pass draws the wall. Row 0 is the top row of the
arrays everywhere, so nothing is flipped. Textures, buffers and bind groups are kept while the size stays the same.

    SlabEngine().render(ground, light, [Slab(48, 28, 260, 458, 34)], Look())   # H x W x 4 uint8, opaque

Settings are all in `Slab` and `Look` (see the package). At most 32 slabs.
"""
from __future__ import annotations

import math
import threading
from typing import Sequence

import numpy as np

__all__ = ['SlabEngine', 'MAXSLABS', 'BLURS', 'blurPlan', 'eye']

MAXSLABS = 32
#: The blur sigmas in design units: the ground's, then the light's near, middle and far reach.
BLURS = (30.0, 7.0, 26.0, 105.0)


def blurPlan(width: int, height: int, sigma: float) -> tuple[int, int, int, float]:
	"""For a sigma in pixels: the mip level to blur on, its working size, and the sigma in its texels."""
	level = min(6, max(0, math.floor(math.log2(sigma / 3))))
	d = 2 ** level
	return level, max(1, int(width / d + 0.5)), max(1, int(height / d + 0.5)), sigma / d


def glassBody(look) -> tuple:
	"""The colour of the glass itself in linear light: the look's own, or the design's neutral smoke (white by day)."""
	if look.glass is None:
		return tuple(a + (b - a)*look.day for a, b in zip((0.0085, 0.0112, 0.0120), (0.66, 0.70, 0.71)))
	return tuple(v/12.92 if v <= 0.04045 else ((v + 0.055)/1.055)**2.4 for v in look.glass)


def eye(look):
	"""The view in picture pixels: (flat, lean, centre, focal, position, forward, right, down)."""
	cam, unit = look.camera, look.unit
	if cam is None:
		zero = (0.0, 0.0, 0.0)
		return True, tuple(look.lean), (0.0, 0.0), 1.0, zero, zero, zero, zero
	return (False, (0.0, 0.0), (cam.centre[0] * unit, cam.centre[1] * unit), cam.focal * unit,
	        tuple(v * unit for v in cam.position), cam.forward, cam.right, cam.down)


_VERTEX = """
@vertex fn vs(@builtin(vertex_index) i: u32) -> @builtin(position) vec4f {
	let p = vec2f(f32((i << 1u) & 2u), f32(i & 2u));
	return vec4f(p * 2.0 - 1.0, 0.0, 1.0);
}
"""

_LINEARISE = """
@group(0) @binding(0) var src: texture_2d<f32>;
@fragment fn fs(@builtin(position) pos: vec4f) -> @location(0) vec4f {
	let c = textureLoad(src, vec2i(pos.xy), 0).rgb;
	return vec4f(select(c / 12.92, pow((c + 0.055) / 1.055, vec3f(2.4)), c >= vec3f(0.04045)), 1.0);
}
"""

_HALVE = """
@group(0) @binding(0) var src: texture_2d<f32>;
@group(0) @binding(1) var samp: sampler;
@fragment fn fs(@builtin(position) pos: vec4f) -> @location(0) vec4f {
	let size = vec2f(max(textureDimensions(src) / 2u, vec2u(1u)));
	return textureSampleLevel(src, samp, pos.xy / size, 0.0);
}
"""

_BLUR = """
struct B { res: vec2f, dir: vec2f, sig: f32, lod: f32, pad: vec2f };
@group(0) @binding(0) var src: texture_2d<f32>;
@group(0) @binding(1) var samp: sampler;
@group(0) @binding(2) var<uniform> u: B;
@fragment fn fs(@builtin(position) pos: vec4f) -> @location(0) vec4f {
	let uv = pos.xy / u.res;
	var a = vec3f(0.0);
	var w = 0.0;
	for (var i = -24; i <= 24; i++) {
		let x = f32(i);
		let k = exp(-x * x / (2.0 * u.sig * u.sig));
		a += k * textureSampleLevel(src, samp, uv + u.dir * x / u.res, u.lod).rgb;
		w += k;
	}
	return vec4f(a / w, 1.0);
}
"""

_MAIN = """
struct U {
	res: vec2f, cen: vec2f, lean: vec2f, fo: f32, unit: f32,
	day: f32, depth: f32, n: u32, flatView: u32,
	c: vec4f, f: vec4f, x: vec4f, y: vec4f,
	glass: vec4f,                              // the body's colour, linear
	r: array<vec4f, 32>, q: array<vec4f, 32>,   // q: radius, smoke
};
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var samp: sampler;
@group(0) @binding(2) var gB: texture_2d<f32>;
@group(0) @binding(3) var gH: texture_2d<f32>;
@group(0) @binding(4) var eB: texture_2d<f32>;
@group(0) @binding(5) var e1: texture_2d<f32>;
@group(0) @binding(6) var e2: texture_2d<f32>;
@group(0) @binding(7) var e3: texture_2d<f32>;

const Y = vec3f(0.2126, 0.7152, 0.0722);

fn hashNoise(at: vec2f) -> f32 {
	var v = vec2u(vec2i(at) + vec2i(65536));
	v = v * 1664525u + vec2u(1013904223u);
	v.x += v.y * 1664525u; v.y += v.x * 1664525u; v ^= v >> vec2u(16u);
	v.x += v.y * 1664525u; v.y += v.x * 1664525u; v ^= v >> vec2u(16u);
	return f32(v.x ^ v.y) / 4294967295.0;
}
fn vn(p: vec2f) -> f32 {
	let i = floor(p);
	var f = fract(p);
	f = f * f * (3.0 - 2.0 * f);
	return mix(mix(hashNoise(i), hashNoise(i + vec2f(1.0, 0.0)), f.x), mix(hashNoise(i + vec2f(0.0, 1.0)), hashNoise(i + vec2f(1.0, 1.0)), f.x), f.y);
}
fn slope(p: vec2f, c: f32) -> vec2f {
	let e = 0.5;
	return vec2f(vn((p + vec2f(e, 0.0)) / c) - vn((p - vec2f(e, 0.0)) / c), vn((p + vec2f(0.0, e)) / c) - vn((p - vec2f(0.0, e)) / c)) / (2.0 * e) * c;
}
fn sd(i: u32, p: vec2f) -> f32 {
	let R = u.r[i];
	let r = u.q[i].x;
	let q = abs(p - R.xy - R.zw * 0.5) - R.zw * 0.5 + r;
	return length(max(q, vec2f(0.0))) + min(max(q.x, q.y), 0.0) - r;
}
// farther than this from the slab's box (and so from the slab) on either axis
fn beyond(i: u32, p: vec2f, reach: f32) -> bool {
	let R = u.r[i];
	let q = abs(p - R.xy - R.zw * 0.5) - R.zw * 0.5;
	return max(q.x, q.y) > reach;
}
fn T(t: texture_2d<f32>, p: vec2f) -> vec3f { return textureSampleLevel(t, samp, p / u.res, 0.0).rgb; }
fn lin(c: vec3f) -> vec3f { return select(c / 12.92, pow((c + 0.055) / 1.055, vec3f(2.4)), c >= vec3f(0.04045)); }
fn enc(c0: vec3f) -> vec3f {
	let c = max(c0, vec3f(0.0));
	return select(12.92 * c, 1.055 * pow(c, vec3f(1.0 / 2.4)) - 0.055, c >= vec3f(0.0031308));
}
fn ridge(d: f32, w: f32) -> f32 { return exp(-d * d / (w * w)); }
fn sq(x: f32) -> f32 { return x * x; }

@fragment fn fs(@builtin(position) pos: vec4f) -> @location(0) vec4f {
	let sp = pos.xy;
	let uS = u.unit;
	let uDay = u.day;
	let uT = u.depth;
	let D = uT * uS;
	// the ray through this pixel: p is where it meets the faces, V how far it slides sideways per unit of depth
	var V = u.lean;
	var p = sp;
	if (u.flatView == 0u) {
		let dir = u.x.xyz * (sp.x - u.cen.x) + u.y.xyz * (sp.y - u.cen.y) + u.f.xyz * u.fo;
		V = dir.xy / dir.z;
		p = u.c.xy - V * u.c.z;
	}
	let vd = V * D;
	let aa = 0.5 * (length(dpdx(p)) + length(dpdy(p)));

	var f = 0u;
	var fd = 1e6;
	for (var i = 0u; i < u.n; i++) {
		if (beyond(i, p, aa)) { continue; }
		let d = sd(i, p);
		if (d < fd) { fd = d; f = i; }
	}
	let cov = clamp(0.5 - fd / aa, 0.0, 1.0);
	var col = vec3f(0.0);

	// a pixel wholly on a face shows nothing behind it
	if (cov < 1.0) {
		let b0 = p + V * (D + 46.0 * uS);
		let KEY = normalize(vec2f(-1.0, 0.30));
		let oa = vd * 1.05 - vec2f(0.0, 1.0) * uS;
		let ob = vd * 1.3 - vec2f(1.0, 7.0) * uS;
		let oc = b0 - p - vec2f(4.0, 18.0) * uS;
		let shadowReach = max(max(length(oa) + 3.0 * uS, length(ob) + 12.0 * uS), length(oc) + 44.0 * uS) + 1.0;
		var sh = 0.0;
		for (var i = 0u; i < u.n; i++) {
			if (beyond(i, p, shadowReach)) { continue; }
			let a = sd(i, p + oa);
			let b = sd(i, p + ob);
			let c = sd(i, p + oc);
			sh = max(sh, (1.0 - smoothstep(-1.0 * uS, 3.0 * uS, a)) * 0.26 + (1.0 - smoothstep(-6.0 * uS, 12.0 * uS, b)) * 0.26 + (1.0 - smoothstep(-26.0 * uS, 44.0 * uS, c)) * 0.28);
		}
		col = lin(T(gB, b0)) * (1.0 - sh * mix(1.05, 0.46, uDay)) + (T(e1, b0) * 0.30 + T(e2, b0) * 0.60 + T(e3, b0) * 0.8) * mix(1.0, 0.30, uDay);

		// SIDE: look down the wall of the slab above this pixel
		var w = -1;
		var wk = 2.0;
		var wc = 0.0;
		let reach = length(vd) + 2.0 * aa;
		for (var i = 0u; i < u.n; i++) {
			if (beyond(i, p, reach)) { continue; }
			let d0 = sd(i, p);
			if (d0 > reach || d0 < -aa) { continue; }
			var lo = 0.0;
			var hi = 1.0;
			for (var k = 0; k < 14; k++) {
				let m1 = mix(lo, hi, 0.38);
				let m2 = mix(lo, hi, 0.62);
				if (sd(i, p + vd * m1) < sd(i, p + vd * m2)) { hi = m2; } else { lo = m1; }
			}
			let tm = (lo + hi) * 0.5;
			let dm = sd(i, p + vd * tm);
			let c = clamp(0.5 - dm / aa, 0.0, 1.0);
			if (c <= 0.0) { continue; }
			lo = 0.0;
			hi = tm;
			for (var k = 0; k < 12; k++) {
				let m = (lo + hi) * 0.5;
				if (sd(i, p + vd * m) < 0.0) { hi = m; } else { lo = m; }
			}
			if (hi < wk) { wk = hi; w = i32(i); wc = c; }
		}
		if (w >= 0) {
			let t = wk;
			let q = p + vd * t;
			let wi = u32(w);
			let n = normalize(vec2f(sd(wi, q + vec2f(1.0, 0.0)) - sd(wi, q - vec2f(1.0, 0.0)), sd(wi, q + vec2f(0.0, 1.0)) - sd(wi, q - vec2f(0.0, 1.0))) + 1e-5);
			let in2 = q - n * 10.0 * uS;   // the light that reached this edge from inside the slab
			let l1 = T(e1, in2);
			let l2 = T(e2, in2);
			let l3 = T(e3, q);
			let h = T(gH, q);
			let fall = mix(1.35, 0.24, smoothstep(0.0, 0.9, pow(t, 0.70)));
			let arc = dot(q, vec2f(n.y, -n.x));
			let kl = clamp(0.5 + 0.5 * dot(n, KEY), 0.0, 1.0);
			let streak = vn(vec2f(arc / (1.2 * uS), 3.0)) * 0.55 + vn(vec2f(arc / (5.0 * uS), 9.0)) * 0.45;
			var g = mix(vec3f(0.013, 0.018, 0.019) + h * 1.5, vec3f(0.50, 0.55, 0.57) * u.glass.rgb / vec3f(0.66, 0.70, 0.71) + h * 0.12, uDay) * mix(fall, mix(1.12, 0.74, t), uDay) * mix(0.45, 1.25, kl);
			g += (l1 * 1.6 + l2 * 2.8 + l3 * 2.2) * fall * mix(1.0, 0.22, uDay) * mix(0.65, 1.1, kl);
			g *= mix(0.965 + 0.07 * streak, 0.985 + 0.03 * streak, uDay);
			// rounded front arris above, thin line of light at the back edge below
			g += (mix(vec3f(0.10, 0.118, 0.122) + h * 1.7, vec3f(0.40), uDay) + (l1 + l2 * 2.2 + l3) * 1.1 * (1.0 - uDay)) * exp(-sq(t * uT / 2.4)) * mix(0.35, 1.1, kl);
			g += (mix(vec3f(0.022, 0.027, 0.028) + h * 0.8, vec3f(0.16), uDay) + (l2 + l3) * 0.5 * (1.0 - uDay)) * ridge((1.0 - t) * uT - 0.8, 0.8);
			col = mix(col, g, wc);
		}
	}

	if (cov > 0.0) {
		let R = u.r[f];
		let Q = u.q[f];
		let inner = max(-fd, 0.0) / uS;
		let sml = min(R.z, R.w) / uS;
		let uv = (p - R.xy) / R.zw;
		let cell = 1.7;
		let g2 = slope(p, cell);
		let hgt = vn(p / cell + 3.7) * 2.0 - 1.0;
		let of_ = g2 * 4.5 * uS;
		let l1 = T(e1, p + of_);
		let l2 = T(e2, p + of_ * 1.6);
		let l3 = T(e3, p);
		let h = T(gH, p + of_);
		let e4 = textureSampleLevel(eB, samp, p / u.res, 0.0);
		let deep = 1.0 - exp(-inner / (sml * 0.18));
		let smoke = u.glass.rgb * Q.y;
		let clearness = mix(mix(0.90, 0.52, deep), mix(0.30, 0.18, deep), uDay) * mix(1.12, 0.82, uv.y);
		var body = smoke + h * clearness;
		let glow = l1 * 0.40 + l2 * 0.62 + l3 * 0.80;
		if (uDay < 0.5) {
			body += glow;
		} else {
			let a = clamp(dot(glow, Y) * 2.2, 0.0, 0.6);
			let hue = glow / max(max(glow.r, max(glow.g, glow.b)), 1e-4);
			body = mix(body, body * mix(vec3f(1.0), hue, 0.7), a);
		}
		let lum = dot(body, Y);
		let crest = smoothstep(-0.1, 0.8, hgt);
		body += mix(vec3f(1.0), body / max(lum, 1e-4) * 0.6, 0.6) * crest * (0.0006 + lum * 0.14) * mix(1.0, 0.10, uDay);
		// through the top of the face you see the far wall: a soft band as deep as the glass
		let th = sd(f, p + vd * 0.62) / uS;
		let seen = smoothstep(-5.0, 3.0, th);
		let el = l1 * 0.9 + l2 * 1.8 + l3 * 1.5;
		let amb = mix(vec3f(0.030, 0.037, 0.039) + h * 0.9, vec3f(0.9), uDay);
		body += (amb * mix(0.42, 0.055, uDay) + el * 0.40 * (1.0 - uDay)) * seen;
		body += (amb * mix(0.38, 0.07, uDay) + el * 0.5 * (1.0 - uDay)) * ridge(th + 1.0, 2.4) * step(1.5, inner);
		let ea = e4.a;
		let em = lin(e4.rgb);
		if (uDay < 0.5) {
			body = body * (1.0 - ea * 0.75) + em * 0.90;
		} else {
			body = mix(body, lin(e4.rgb / max(ea, 1e-3)), ea);
		}
		body += crest * em * mix(0.06, 0.02, uDay);
		// soft arris all round, brightest where it turns to the light above and where it meets the side below
		let up = mix(1.0, 0.55, smoothstep(0.0, 0.9, uv.y * 0.6 + uv.x * 0.4));
		// the room's light lies across the face, seen at a glance because we stand to one side
		let sheen = exp(-sq((uv.x + uv.y * 0.30 - 0.20) / 0.34));
		body += amb * sheen * mix(0.30, 0.05, uDay) * (1.0 - ea * 0.7);
		body += (amb * 0.55 * up + el * 0.8 * (1.0 - uDay)) * exp(-inner / (sml * 0.02 + 2.2)) * mix(0.8, 0.25, uDay);
		body += (amb * 1.7 * up + el * 1.6 * (1.0 - uDay)) * ridge(inner - 0.8, 0.8) * mix(1.0, 0.35, uDay);
		col = mix(col, lin(clamp(enc(body), vec3f(0.0), vec3f(1.0))), cov);
	}
	return vec4f(enc(clamp(col, vec3f(0.0), vec3f(1.0))) + (hashNoise(p + 91.0) - 0.5) / 200.0, 1.0);
}
"""

_LINEAR_FORMAT = 'rgba16float'


class _Plate:
	"""Everything that lasts while the picture stays one size."""

	def __init__(self, engine: 'SlabEngine', width: int, height: int, unit: float):
		wgpu, device = engine.wgpu, engine.device
		use = wgpu.TextureUsage
		self.key = (width, height, unit)
		plans = [blurPlan(width, height, s * unit) for s in BLURS]
		self.levels = min(7, int(math.log2(max(1, min(width, height)))) + 1)

		def texture(w, h, fmt, usage, levels=1):
			return device.create_texture(size=(w, h, 1), format=fmt, usage=usage, mip_level_count=levels)

		self.ground = texture(width, height, 'rgba8unorm', use.TEXTURE_BINDING | use.COPY_DST)
		self.light = texture(width, height, 'rgba8unorm', use.TEXTURE_BINDING | use.COPY_DST)
		rendered = use.RENDER_ATTACHMENT | use.TEXTURE_BINDING
		linear = [texture(width, height, _LINEAR_FORMAT, rendered, self.levels) for _ in range(2)]
		# each chain: its passes (pipeline, bind group, target view), recorded again for every picture
		self.chains = []
		for source, mips in zip((self.ground, self.light), linear):
			views = [mips.create_view(base_mip_level=i, mip_level_count=1) for i in range(self.levels)]
			steps = [(engine.linearise, engine.group(engine.linearise, source.create_view()), views[0])]
			for i in range(1, self.levels):
				steps.append((engine.halve, engine.group(engine.halve, views[i - 1], engine.sampler), views[i]))
			self.chains.append(steps)

		self.blurred, self.blurs = [], []
		for index, (level, w, h, sigma) in enumerate(plans):
			level = min(level, self.levels - 1)
			first, second = (texture(w, h, _LINEAR_FORMAT, rendered) for _ in range(2))
			source = linear[0 if index == 0 else 1].create_view()
			steps = []
			for src, dst, direction, lod in ((source, first, (1, 0), level), (first.create_view(), second, (0, 1), 0)):
				data = np.array([w, h, *direction, sigma, lod, 0, 0], np.float32)
				uniform = device.create_buffer_with_data(data=data, usage=wgpu.BufferUsage.UNIFORM)
				steps.append((engine.blur, engine.group(engine.blur, src, engine.sampler, engine.whole(uniform)), dst.create_view()))
			self.blurs.append(steps)
			self.blurred.append(second.create_view())

		self.uniform = device.create_buffer(size=_UNIFORM_SIZE, usage=wgpu.BufferUsage.UNIFORM | wgpu.BufferUsage.COPY_DST)
		self.output = texture(width, height, 'rgba8unorm', use.RENDER_ATTACHMENT | use.COPY_SRC)
		self.row = (width * 4 + 255) // 256 * 256
		self.readback = device.create_buffer(size=self.row * height, usage=wgpu.BufferUsage.COPY_DST | wgpu.BufferUsage.MAP_READ)
		self.main = engine.group(engine.main, engine.whole(self.uniform), engine.sampler, self.ground.create_view(), self.blurred[0],
		                         self.light.create_view(), *self.blurred[1:])
		self.rgba = np.full((height, width, 4), 255, np.uint8)
		self.groundSeen = None


_UNIFORM_SIZE = 128 + 2 * 16 * MAXSLABS


class SlabEngine:
	"""One wgpu device and its four pipelines. `render` may be called from any thread, one call at a time."""

	def __init__(self):
		import wgpu
		self.wgpu = wgpu
		adapter = wgpu.gpu.request_adapter_sync(power_preference='high-performance')
		if adapter is None:
			raise RuntimeError('no wgpu adapter')
		self.device = adapter.request_device_sync()
		self.queue = self.device.queue
		info = adapter.info
		self.description = f"{info.get('backend_type', '?')} {info.get('device', '?')}"
		self.lock = threading.Lock()
		self.sampler = self.device.create_sampler(mag_filter='linear', min_filter='linear', mipmap_filter='nearest',
		                                          address_mode_u='clamp-to-edge', address_mode_v='clamp-to-edge')
		self.linearise = self._pipeline(_LINEARISE, _LINEAR_FORMAT)
		self.halve = self._pipeline(_HALVE, _LINEAR_FORMAT)
		self.blur = self._pipeline(_BLUR, _LINEAR_FORMAT)
		self.main = self._pipeline(_MAIN, 'rgba8unorm')
		self._plate = None

	def _pipeline(self, source: str, fmt: str):
		module = self.device.create_shader_module(code=_VERTEX + source)
		return self.device.create_render_pipeline(
			layout='auto', vertex={'module': module, 'entry_point': 'vs'},
			fragment={'module': module, 'entry_point': 'fs', 'targets': [{'format': fmt}]},
			primitive={'topology': 'triangle-list'})

	@staticmethod
	def whole(buffer) -> dict:
		return {'buffer': buffer, 'offset': 0, 'size': buffer.size}

	def group(self, pipeline, *resources):
		return self.device.create_bind_group(layout=pipeline.get_bind_group_layout(0),
		                                     entries=[{'binding': i, 'resource': r} for i, r in enumerate(resources)])

	def render(self, ground: np.ndarray, light: np.ndarray, slabs: Sequence, look) -> np.ndarray:
		"""The wall as H x W x 4 uint8. The ground is not uploaded or blurred again while it is the same array object."""
		if len(slabs) > MAXSLABS:
			raise ValueError(f'{len(slabs)} slabs; the wall holds at most {MAXSLABS}')
		height, width = ground.shape[:2]
		if light.shape[:2] != (height, width):
			raise ValueError(f'ground is {ground.shape}, light is {light.shape}')
		with self.lock:
			plate = self._plate
			if plate is None or plate.key != (width, height, look.unit):
				self._plate = None
				plate = self._plate = _Plate(self, width, height, look.unit)
			return self._draw(plate, ground, light, slabs, look)

	def _upload(self, texture, array: np.ndarray):
		h, w = array.shape[:2]
		self.queue.write_texture({'texture': texture, 'mip_level': 0, 'origin': (0, 0, 0)}, np.ascontiguousarray(array, np.uint8),
		                         {'offset': 0, 'bytes_per_row': w * 4, 'rows_per_image': h}, (w, h, 1))

	def _draw(self, plate: _Plate, ground, light, slabs, look) -> np.ndarray:
		width, height, unit = plate.key
		fresh = plate.groundSeen is not ground
		if fresh:
			plate.rgba[..., :3] = ground
			self._upload(plate.ground, plate.rgba)
		self._upload(plate.light, light)

		flat, lean, centre, focal, position, forward, right, down = eye(look)
		data = np.zeros(_UNIFORM_SIZE // 4, np.float32)
		data[:10] = (width, height, *centre, *lean, focal, unit, look.day, look.depth)
		data[10:12].view(np.uint32)[:] = (len(slabs), int(flat))
		data[12:28] = (*position, 0, *forward, 0, *right, 0, *down, 0)
		data[28:31] = glassBody(look)
		for i, s in enumerate(slabs):
			data[32 + 4 * i:36 + 4 * i] = (s.x, s.y, s.w, s.h)
			data[32 + 4 * (MAXSLABS + i):34 + 4 * (MAXSLABS + i)] = (s.r, s.smoke)
		self.queue.write_buffer(plate.uniform, 0, data)

		encoder = self.device.create_command_encoder()

		def draw(pipeline, group, view):
			pass_ = encoder.begin_render_pass(color_attachments=[{'view': view, 'load_op': 'clear', 'store_op': 'store', 'clear_value': (0, 0, 0, 1)}])
			pass_.set_pipeline(pipeline)
			pass_.set_bind_group(0, group)
			pass_.draw(3)
			pass_.end()

		for step in (plate.chains[0] + plate.blurs[0] if fresh else []):
			draw(*step)
		for step in plate.chains[1]:
			draw(*step)
		for blur in plate.blurs[1:]:
			for step in blur:
				draw(*step)
		draw(self.main, plate.main, plate.output.create_view())
		encoder.copy_texture_to_buffer({'texture': plate.output}, {'buffer': plate.readback, 'offset': 0, 'bytes_per_row': plate.row, 'rows_per_image': height},
		                               (width, height, 1))
		self.queue.submit([encoder.finish()])
		plate.groundSeen = ground

		plate.readback.map_sync(self.wgpu.MapMode.READ)
		raw = np.frombuffer(plate.readback.read_mapped(copy=True), np.uint8)
		plate.readback.unmap()
		return np.ascontiguousarray(raw.reshape(height, plate.row)[:, :width * 4].reshape(height, width, 4))
