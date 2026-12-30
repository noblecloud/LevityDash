"""`wind` on the GPU: the lit tube stage (the letter's body, its frayed downwind edge and its soft shadow) in WGSL.

See `gpu.py` for the substrate. What stays on the CPU for wind, and why: the orientation field (structure tensor,
counter clearance, seeded twists), the RK2 streamline tracing of the body threads and wisps, and the accumulation of
thousands of line samples into their density layers are geometry and seeded line work over the canvas; the tube's
height, normals and facing that the threads shade against are prepared CPU-side with the look's own fields, and the
`_Layer.picture` blurs of the accumulated lines stay there too (they crop and use scipy's truncate=2.5). The GPU takes
the per-pixel body stage: the lit solid under the threads, its downwind fray, and the shifted, blurred shadow laid
under it. The result is the linear premultiplied `out` `wind.render` has after its shadow, ready for the CPU threads,
wisps and final lift.

`render_gpu(canvas, **settings)` has the same result and contract as `wind.render` (premultiplied RGBA float, H x W x 4).
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as nd

from . import gpu, over, smoothstep, wind

__all__ = ['render_gpu']


_WIND_SHADOW = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tMask: texture_2d<f32>;
fn getC(t: texture_2d<f32>, size: vec2<i32>, p: vec2<i32>) -> f32 {
    if (p.x < 0 || p.y < 0 || p.x >= size.x || p.y >= size.y) { return 0.0; }
    return textureLoad(t, p, 0).r;
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let size = vec2<i32>(i32(u.a.x), i32(u.a.y));
    let c = vec2<f32>(f32(p.x), f32(p.y)) - vec2<f32>(u.a.z, u.a.w);
    let lo = vec2<i32>(floor(c));
    let f = c - vec2<f32>(lo);
    let hi = lo + vec2<i32>(1);
    let a = getC(tMask, size, lo);
    let b = getC(tMask, size, vec2<i32>(hi.x, lo.y));
    let c2 = getC(tMask, size, vec2<i32>(lo.x, hi.y));
    let d = getC(tMask, size, hi);
    let v = mix(mix(a, b, f.x), mix(c2, d, f.x), f.y);
    return vec4<f32>(v, 0.0, 0.0, 0.0);
}
"""

_WIND_BODY = """
struct U { a: vec4<f32>, b: vec4<f32>, c: vec4<f32>, d: vec4<f32>, e: vec4<f32>, f: vec4<f32>, g: vec4<f32>, h: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tFields: texture_2d<f32>;
@group(0) @binding(2) var tMask: texture_2d<f32>;
@group(0) @binding(3) var tDist: texture_2d<f32>;
@group(0) @binding(4) var tShadow: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let small = u.a.x;
    let stroke = u.a.y;
    let speed = u.a.z;
    let body = u.a.w;
    let wx = u.b.x;
    let wy = u.b.y;
    let overcast = u.b.z;
    let level = u.b.w;
    let ink = u.c.rgb;
    let key = u.d.rgb;
    let sky = u.e.rgb;
    let litTint = u.f.rgb;
    let shadeTint = u.g.rgb;
    let bright = u.g.w;
    let dark = u.h.rgb;
    let fields = textureLoad(tFields, p, 0);
    let facing = fields.r;
    let gx = fields.g;
    let gy = fields.b;
    let clear = fields.a;
    let mask = textureLoad(tMask, p, 0).r;
    let dist = textureLoad(tDist, p, 0).r;
    let shadow = textureLoad(tShadow, p, 0).r;
    let diffuse = clamp((facing + 0.35) / 1.35, 0.0, 1.0);
    let deep = ink * vec3<f32>(0.10, 0.18, 0.34);
    let pale = ink * vec3<f32>(0.42, 0.57, 0.80);
    var underColour = (deep * shadeTint + (pale * litTint - deep * shadeTint) * pow(diffuse, 1.6)) * bright;
    underColour += (ink * (0.86 + 0.3 * diffuse) * bright - underColour) * (0.9 * small);
    let lee = clamp((gx * wx + gy * wy) / (sqrt(gx * gx + gy * gy) + 1e-9), 0.0, 1.0) * clear;
    let fray = lee * smoothstep(-stroke * 0.8, 0.0, dist) * (0.35 + 0.45 * speed) * (1.0 - small);
    let cover = mask * (1.0 - fray) * min(body * (1.15 + 0.3 * small), 0.97);
    var out = vec4<f32>(underColour * cover, cover);
    let sa = shadow * (0.34 * (0.4 + 0.6 * body) * (1.0 - 0.4 * small));
    out = out + vec4<f32>(dark * sa, sa) * (1.0 - out.a);
    return out;
}
"""

gpu._PROGRAMS['windshadow'] = _WIND_SHADOW
gpu._PROGRAMS['windbody'] = _WIND_BODY


def _render(engine, canvas, speed, angle, density, fine, curl, body):
	h, w = canvas.shape
	px = float(canvas.px)
	rng = canvas.rng(11)
	light = canvas.light
	dist = np.ascontiguousarray(canvas.distance)
	inside = canvas.mask > 0.5
	if not inside.any():
		return np.zeros((h, w, 4), np.float32)
	small = 1 - float(smoothstep(45, 170, px))
	stroke = float(np.clip(canvas.stroke, 0.035, 0.16))
	radius = max(stroke * px, 1.5)

	turn = np.radians(angle)
	wind_v = np.array((np.cos(turn), -np.sin(turn)), np.float32)

	# The tube: exactly as `wind.render` (the threads shade against these fields)
	depth = np.clip(-dist / (stroke * 1.05), 0, 1)
	height = nd.gaussian_filter(np.sqrt(depth * (2 - depth)), max(radius * 0.16, 0.7))
	hy, hx = np.gradient(height)
	slope = np.stack((hx, hy), -1).astype(np.float32) * radius
	normal = wind._unit(np.dstack((-slope, np.ones((h, w), np.float32))))
	toward = wind._unit(np.array(light.toward, np.float32))
	facing = normal @ toward
	halfv = wind._unit(toward + np.array((0, 0, 1), np.float32))

	eddy_size = 0.42
	psi = wind._noise(canvas, eddy_size, 3, 2, 0.35)
	py, px_ = np.gradient(psi)
	eddy = np.stack((py, -px_), -1).astype(np.float32) * (eddy_size * px * 0.33)
	stir = curl * (0.35 + 0.65 * speed)
	air = wind._unit(wind_v + eddy * (stir * 0.95)).astype(np.float32)

	soft = nd.gaussian_filter(dist, max(radius * 0.18, 0.8))
	gy, gx = np.gradient(soft)
	spread = max(radius * 0.55, 1.0)
	jxx, jyy, jxy = (nd.gaussian_filter(f, spread) for f in (gx * gx, gy * gy, gx * gy))
	strength_t = np.hypot(jxx - jyy, 2 * jxy) + 1e-12
	along = np.stack(((jyy - jxx) / strength_t, -2 * jxy / strength_t), -1)
	sure = np.clip(strength_t / (jxx + jyy + 1e-12), 0, 1)[..., None]
	turning = wind._corners(canvas, dist, wind_v, radius)
	if turning.any():
		wxx, wyy, wxy = (nd.gaussian_filter(f, spread * 2) for f in (gx * gx, gy * gy, gx * gy))
		broad = np.hypot(wxx - wyy, 2 * wxy) + 1e-12
		along += (np.stack(((wyy - wxx) / broad, -2 * wxy / broad), -1) - along) * turning[..., None]
		along /= np.sqrt((along * along).sum(-1, keepdims=True)) + 1e-9
		sure += (np.clip(broad / (wxx + wyy + 1e-12), 0, 1)[..., None] - sure) * turning[..., None]
	wx, wy = float(wind_v[0]), float(wind_v[1])
	lean = np.array((wx * wx - wy * wy, 2 * wx * wy), np.float32)
	near = smoothstep(0.09, 0.0, dist)[..., None]
	hold = near * sure * (0.96 - 0.12 * speed - 0.2 * speed ** 3)
	mixed = along * hold + lean * (1 - hold)
	twist = (wind._noise(canvas, 0.3, 5) * (0.09 + 0.3 * stir)).astype(np.float32)
	regions, _ = nd.label(dist > -0.004)
	rim = np.unique(np.concatenate((regions[0], regions[-1], regions[:, 0], regions[:, -1])))
	counters = (dist > 0) & ~np.isin(regions, rim[rim > 0])
	clear_of_counter = np.ones((h, w), np.float32)
	if counters.any():
		clear_of_counter = smoothstep(stroke * 0.8, stroke * 2.4, nd.distance_transform_edt(~counters) / px).astype(np.float32)
	mixed += (along - mixed) * (1 - clear_of_counter[..., None])
	phi = 0.5 * np.arctan2(mixed[..., 1], mixed[..., 0]) + twist * clear_of_counter
	course = np.stack((np.cos(phi), np.sin(phi)), -1).astype(np.float32)

	def combed(p, last, i):
		d = wind._at(course, p)
		d = np.where((d * last).sum(-1, keepdims=True) < 0, -d, d)
		return wind._unit(d)

	ink = wind._linear(canvas.ink[:3])
	key = np.asarray(light.key, np.float32)
	sky = np.asarray(light.ambient, np.float32)
	bright = 0.82 + 0.18 * light.level
	sunny = key / key.max()
	lit_tint = sunny * 0.8 + 0.2
	shade_tint = sky * np.array((0.72, 0.86, 1.0), np.float32)

	def shade(p, tangent, base):
		"""Colour of a thread of own colour `base` at points `p` running along `tangent`."""
		diffuse = np.clip((wind._at(facing, p) + 0.35) / 1.35, 0, 1)[..., None]
		climb = (wind._at(slope, p) * tangent).sum(-1)
		t3 = wind._unit(np.concatenate((tangent, climb[..., None]), -1))
		silk = (np.clip(1 - (t3 @ halfv) ** 2, 0, 1) ** 9)[..., None]
		tone = shade_tint * 0.42 * (1 - diffuse) + lit_tint * (0.13 + 0.9 * diffuse ** 1.4)
		sheen = silk * diffuse ** 2 * (1 - 0.6 * light.overcast)
		return (base * tone + sunny * (ink * 0.6 + 0.4) * sheen * 0.3) * bright

	def tints(n, level_low, level_high):
		"""Cool white, with a little cyan and lavender."""
		palette = np.array(((1.0, 1.0, 1.0), (0.62, 0.93, 1.0), (0.83, 0.75, 1.0), (0.9, 0.97, 1.0)), np.float32)
		pick = palette[rng.choice(4, n, p=(0.42, 0.24, 0.2, 0.14))]
		return ink * pick * rng.uniform(level_low, level_high, (n, 1)).astype(np.float32)

	# --- GPU: the lit body, its frayed downwind edge and the shadow under it -----------------------------------------
	gx_, gy_ = np.gradient(nd.gaussian_filter(dist, max(px * 0.01, 0.8)))[::-1]
	fields = np.stack((facing, gx_, gy_, clear_of_counter), -1).astype(np.float32)
	txFields = engine.upload_rgba('wind~fields', fields)
	txMask = engine.upload('wind~mask', canvas.mask.astype(np.float32))
	txDist = engine.upload('wind~dist', dist)
	enc = engine.begin()
	offset = max(px * 0.012, 0.6)
	shadow0 = engine.target('wind~shadow0', w, h)
	engine.draw(enc, 'windshadow', shadow0, textures=(txMask,), uniform=gpu._u(w, h, offset * 0.5, offset))
	shadowT = engine.blur(enc, shadow0, 'wind~shadow', max(px * 0.025, 0.8))
	target = engine.target('wind~body', w, h)
	engine.draw(enc, 'windbody', target, textures=(txFields, txMask, txDist, shadowT),
	            uniform=gpu._u(
		            small, stroke, speed, body,
		            wx, wy, light.overcast, light.level,
		            *ink, 0.0,
		            *key, 0.0,
		            *sky, 0.0,
		            *lit_tint, 0.0,
		            *shade_tint, bright,
		            *wind._linear((0.05, 0.09, 0.18)), 0.0))
	out = engine.read_rgba(enc, target)
	# the shader's last field packs the shade tint; brightness travels in b (see uniform above)
	strength = 1.35 * (1 - 0.6 * light.overcast) * (1 - 0.30 * (1 - light.level))

	# --- body threads: exactly as `wind.render` ---------------------------------
	outside = (~nd.binary_dilation(counters, iterations=2)).astype(np.float32)
	away = np.zeros((h, w), np.float32) + np.clip((gx_ * wx + gy_ * wy) / (np.hypot(gx_, gy_) + 1e-9), 0, 1)
	lee_wide = nd.gaussian_filter(away * wind._open_downwind(dist, wind_v, px), max(px * 0.012, 0.8)).astype(np.float32)
	wide = max(px * 0.0021 * (1.6 - 1.2 * fine), 0.42)
	ys, xs = np.nonzero(inside)
	area = len(ys) / (px * px)
	count = int(np.clip(area * px / wide * (0.35 + 1.3 * density) * 2.4, 60, 9000))
	step = max(px * 0.011, 0.9)
	sub = int(np.ceil(step / 1.1))
	ds = step / sub
	skeins = wind._noise(canvas, 0.07, 31)
	for share, level, sigma, reach, power in (
		(0.75, (0.06, 0.40), wide * 1.8, 0.45, 0.8),
		(0.65, (0.45, 1.2), wide * 0.85, 0.45, 0.8),
		(0.14, (1.15, 1.65), wide * 0.5, 0.50, 1.1),
	):
		n = max(int(count * share), 8)
		pick = rng.integers(0, len(ys), n)
		seeds = (np.stack((xs[pick], ys[pick]), -1) + rng.random((n, 2)) - 0.5).astype(np.float32)
		first = wind._at(course, seeds)
		first = np.where((first @ wind_v)[:, None] < 0, -first, first)
		steps = max(int(reach * px / step / 2), 3)
		ahead = wind._trace(seeds, first, steps, step, combed)
		behind = wind._trace(seeds, -first, steps, step, combed)
		line = np.concatenate((behind[:0:-1], ahead))
		t = np.arange(sub, dtype=np.float32)[:, None, None, None] / sub
		fine_line = (line[:-1] * (1 - t) + line[1:] * t).transpose(1, 0, 2, 3).reshape(-1, n, 2)
		tangent = wind._unit(line[1:] - line[:-1])
		s = np.linspace(0, 1, len(fine_line), dtype=np.float32)[:, None]
		start = rng.uniform(0.0, 0.3, n).astype(np.float32)
		stop = rng.uniform(0.7, 1.0, n).astype(np.float32)
		ends = smoothstep(start, start + 0.2, s) * smoothstep(stop, stop - 0.25, s)
		p = fine_line.reshape(-1, 2)
		stray = rng.exponential(0.008 + 0.05 * speed, n).astype(np.float32) * (1 - small) + 1e-4
		leeward = wind._at(lee_wide, p)
		beyond = np.broadcast_to(stray, (len(fine_line), n)).reshape(-1) * leeward
		d = wind._at(dist, p)
		outdoors = np.exp(-np.maximum(d, 0) / (beyond * 0.7 + 1e-5)) * smoothstep(0.0, 0.6, leeward)
		edge = np.where(d > 0.004, outdoors * wind._at(outside, p), np.maximum(smoothstep(0.004, -0.009, d), outdoors * 0.9 * wind._at(outside, p)))
		amount = ends.reshape(-1) * edge * power * ds * 2.5066 * np.hypot(sigma, 0.4)
		own = tints(n, *level) * np.clip(1 + 0.28 * wind._at(skeins, seeds), 0.45, 1.5)[:, None].astype(np.float32)
		if level[1] < 0.6:
			own = own * np.array((0.62, 0.85, 1.3), np.float32)
		if level[0] > 1:
			amount *= 0.25 + 0.75 * wind._at(sure[..., 0], p) ** 2
		amount = wind._even(p, amount, (h, w), max(radius * 0.3, 2.0))
		layer = wind._Layer((h, w))
		own = np.broadcast_to(own, (len(line) - 1, n, 3)).reshape(-1, 3)
		lit = shade(((line[1:] + line[:-1]) / 2).reshape(-1, 2), tangent.reshape(-1, 2), own)
		layer.add(p, amount, np.repeat(lit.reshape(len(line) - 1, n, 3), sub, 0).reshape(-1, 3))
		piled = layer.picture(sigma)
		piled *= (1 - 0.75 * small)
		out = over(piled, out)

	out = over(wind._wisps(canvas, rng, wind_v, air, along, shade, tints, speed, density, wide, step, stroke) * (1 - 0.85 * small), out)

	yy, xx = np.mgrid[0:h, 0:w]
	margin = np.minimum(np.minimum(xx, w - 1 - xx), np.minimum(yy, h - 1 - yy)).astype(np.float32)
	out *= smoothstep(1.0, max(0.13 * px, 2.0), margin)[..., None]
	alpha = np.clip(out[..., 3:], 0, 1)
	colour = out[..., :3] / (alpha + 1e-6) * (1.34 - 0.16 * light.level)
	colour = wind._srgb(np.where(colour > 0.7, 0.7 + 0.3 * np.tanh((colour - 0.7) / 0.3), colour))
	return np.concatenate((colour * alpha, alpha), -1).astype(np.float32)


def render_gpu(canvas, speed=0.45, angle=0.0, density=0.5, fine=0.5, curl=0.35, body=0.6) -> np.ndarray:
	"""`wind.render` on the GPU (same result, premultiplied RGBA float H x W x 4); needs an adapter."""
	engine = gpu.engine()
	if engine is None:
		raise RuntimeError('no wgpu adapter')
	with engine.lock:
		return _render(engine, canvas, speed, angle, density, fine, curl, body)
