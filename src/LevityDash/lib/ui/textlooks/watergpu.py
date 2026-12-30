"""`water` on the GPU: the glass, the drops and the light in WGSL; the outline, the swell and the drop placement stay on the CPU.

See `gpu.py` for the substrate. `render_gpu(canvas, **settings)` has the same result and contract as `water.render`
(premultiplied RGBA float, H x W x 4).

What stays on the CPU, and why:

- the outline (`_signed`, the two uneven-ness noises, the gaussian) and the swell (`_swell`: a sparse Poisson solve):
  distance transforms and a sparse linear system, shape work over the letters, not per pixel;
- the smooth noise fields (numpy's cubic spline): `canvas.noise` calls, some of them before the shape is even known;
- the drops' and glints' placement (`_place_drops`, the seeded selection): a seeded list of positions and sizes, not per pixel;
- two gaussian blurs the shading reads (`lean`, over the drop-shaded fields): scipy's gaussian over slices.

Everything per-pixel and after the fields are built — the rim's refraction line, the shoulder, the caustic crescent, the
hairline, the fresnel glow, the window glints, the shadow behind and the spot glints — runs in WGSL here.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as nd

from . import gpu, water
from . import smoothstep

__all__ = ['render_gpu']


_SHADE = """
struct U {
    a: vec4<f32>,   // width, height, px, fine
    b: vec4<f32>,   // half, body, gloss, caustic
    c: vec4<f32>,   // ax, ay, level, overcast
    d: vec4<f32>,   // water rgb, day
    e: vec4<f32>,   // ink rgb, small_print
    f: vec4<f32>,   // key rgb, 0
    g: vec4<f32>,   // sky rgb, 0
};
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tA: texture_2d<f32>;   // depth, radius, sx, sy
@group(0) @binding(2) var tB: texture_2d<f32>;   // v, loose, shadow, thrown
@group(0) @binding(3) var tC: texture_2d<f32>;   // turns, sparks, lean, alpha edge
@group(0) @binding(4) var tD: texture_2d<f32>;   // n17, n25, 0, 0

fn sstep(lo: f32, hi: f32, x: f32) -> f32 {
    let t = clamp((x - lo) / (hi - lo), 0.0, 1.0);
    return t * t * (3.0 - 2.0 * t);
}
fn srgb1(v: f32) -> f32 {
    let c = clamp(v, 0.0, 1.0);
    return select(c * 12.92, 1.055 * pow(c, 1.0 / 2.4) - 0.055, c > 0.0031308);
}
fn srgb3(c: vec3<f32>) -> vec3<f32> {
    return vec3<f32>(srgb1(c.r), srgb1(c.g), srgb1(c.b));
}
fn layer(col: vec3<f32>, amount: f32) -> vec4<f32> {
    let a = clamp(amount, 0.0, 1.0);
    return vec4<f32>(srgb3(col) * a, a);
}
fn over(top: vec4<f32>, under: vec4<f32>) -> vec4<f32> {
    return top + under * (1.0 - top.a);
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let width = u.a.x;
    let height = u.a.y;
    let px = u.a.z;
    let fine = u.a.w;
    let half = u.b.x;
    let body = u.b.y;
    let gloss = u.b.z;
    let caustic = u.b.w;
    let ax = u.c.x;
    let ay = u.c.y;
    let level = u.c.z;
    let overcast = u.c.w;
    let water = u.d.rgb;
    let day = u.d.w;
    let ink = u.e.rgb;
    let smallPrint = u.e.w;
    let key = u.f.rgb;
    let sky = u.g.rgb;

    let white = (0.88 + 0.12 * key) * ink;
    let warm = (0.45 + 0.55 * key) * ink * (0.6 + 0.4 * water);
    let bright = (0.45 * sky + 0.55) * (0.7 + 0.3 * water) * ink * day;
    let dark = water * vec3<f32>(0.022, 0.035, 0.06) * (0.4 + 0.6 * sky);

    let a = textureLoad(tA, p, 0);
    let b = textureLoad(tB, p, 0);
    let c = textureLoad(tC, p, 0);
    let d = textureLoad(tD, p, 0);
    let depth = a.r;
    let radius = a.g;
    let sx = a.z;
    let sy = a.w;
    let v = b.r;
    let loose = b.g > 0.5;
    let shadow = b.b;
    let thrown = b.a;
    let turns = c.r;
    let sparks = c.g;
    let lean = c.b;
    let alphaEdge = c.a;
    let n17 = d.r;
    let n25 = d.g;

    let t = clamp(depth / radius, 0.0, 1.0);
    let slope = sqrt(sx * sx + sy * sy);
    let ox = sx / (slope + 1e-5);
    let oy = sy / (slope + 1e-5);
    let toward = ox * ax + oy * ay;
    let modest = 1.0 - sstep(80.0, 260.0, px);

    var outv = vec4<f32>(0.0);

    // the clear middle: the world upside down in a lens
    var seen = clamp(0.5 + 0.6 * (v - 0.5) - 1.1 * lean, 0.0, 1.0);
    if (loose) {
        seen = clamp(0.5 + 0.9 * (v - 0.5) - 0.5 * toward * (1.0 - t), 0.0, 1.0);
    }
    seen = sstep(0.0, 1.0, seen);
    let film = (0.02 + 0.52 * body * body) * (1.0 + 0.25 * overcast) + 0.04 * (1.0 - level) + 0.3 * smallPrint + 0.19 * (1.0 - sstep(80.0, 260.0, px));
    let mid = dark * (1.0 - seen) + bright * seen;
    let strength = film * (0.8 + 0.55 * abs(seen - 0.45));
    outv = over(layer(mid, alphaEdge * strength), outv);

    // the dark refraction line under the rim that faces the light
    let litSide = sstep(-0.15, 0.8, toward);
    let inner = radius * (0.10 + 0.22 * litSide);
    let line = clamp((inner - depth) / max(radius * 0.09, 1.0) + 0.5, 0.0, 1.0);
    outv = over(layer(dark, alphaEdge * line * (0.22 + 0.66 * litSide) * (0.55 + 0.45 * fine)), outv);
    // its shoulder, fading inwards
    let shoulder = exp(-(depth / (radius * 0.45)) * (depth / (radius * 0.45)));
    outv = over(layer(dark, alphaEdge * shoulder * litSide * 0.28), outv);

    // the caustic: light gathered into a crescent inside the far rim
    let away = sstep(-0.38, 0.85, -toward);
    var swell = clamp(0.82 + 0.36 * n17 + 1.6 * clamp(turns, 0.0, 0.2), 0.3, 1.3);
    if (loose) {
        swell = 1.15;
    }
    let outer = max(radius * 0.085, 0.8);
    let reach = outer + radius * (0.34 + 0.2 * modest) * away * swell;
    let rise = clamp(depth - outer + 0.5, 0.0, 1.0);
    let core = rise * pow(clamp(1.0 - (depth - outer) / max(reach - outer, 1.0), 0.0, 1.0), 0.7);
    let spread = rise * exp(-((depth - outer) / max(radius * 0.42, 1.5)) * ((depth - outer) / max(radius * 0.42, 1.5)));
    let power = (0.45 + 0.55 * min(caustic / 0.7, 1.3)) * (1.0 - 0.12 * overcast);
    outv = over(layer(bright, alphaEdge * spread * away * 0.42 * power), outv);
    let hot = clamp(core * sstep(0.02, 0.6, away) * 1.5 * swell, 0.0, 1.0);
    outv = over(layer(warm + (white - warm) * sstep(0.55, 1.0, hot * swell), alphaEdge * hot * power), outv);

    // the hairline of surface seen at a slant, all the way round
    let thick = max(0.0095 * px, 1.1 + 0.25 * modest);
    let hair = clamp(thick - depth + 0.5, 0.0, 1.0);
    var shine = 0.52 + 0.42 * sstep(0.0, 0.95, -toward) + 0.14 * sstep(0.55, 1.0, toward) + 0.3 * modest;
    shine = shine * clamp(1.0 + 0.22 * n25, 0.6, 1.25);
    if (loose) {
        shine = 0.25 + 0.6 * sstep(-0.3, 0.9, -toward);
    }
    outv = over(layer(bright * 0.5 + white * 0.5, alphaEdge * hair * shine * (0.35 + 0.65 * min(gloss / 0.7, 1.25))), outv);
    // and the soft glow of the surface turning away just within it
    let fresnel = exp(-(depth / max(radius * 0.3, 1.0)) * (depth / max(radius * 0.3, 1.0))) * (1.0 - 0.7 * litSide);
    outv = over(layer(bright, alphaEdge * fresnel * (0.11 + 0.10 * (1.0 - level) + 0.18 * modest)), outv);

    outv = over(layer(white, sparks * min(gloss / 0.6, 1.0) * (1.0 - 0.15 * overcast)), outv);

    // what falls on the glass behind
    let outside = 1.0 - alphaEdge;
    var behind = layer(dark * 0.5, outside * shadow * (0.34 - 0.08 * overcast + 0.06 * (1.0 - level)));
    behind = over(layer(warm, outside * thrown * clamp(shadow * 1.6, 0.0, 1.0) * caustic * 0.55 * (1.0 - 0.45 * overcast)), behind);
    outv = over(outv, behind);

    // nothing may reach the picture's own edge
    let ramp = max(0.02 * px, 2.0);
    let fy = clamp(min(f32(p.y), height - 1.0 - f32(p.y)) / ramp, 0.0, 1.0);
    let fx = clamp(min(f32(p.x), width - 1.0 - f32(p.x)) / ramp, 0.0, 1.0);
    outv = outv * (fy * fx);
    return outv;
}
"""


def _pack(engine, name: str, *channels):
	"""Four H x W float32 planes as one rgba32float texture."""
	h, w = channels[0].shape
	planes = [np.asarray(c, np.float32) for c in channels] + [np.zeros((h, w), np.float32)] * (4 - len(channels))
	data = np.ascontiguousarray(np.stack(planes[:4], axis=-1), np.float32)
	target = engine.target(name, w, h, 'rgba32float')
	engine.queue.write_texture({'texture': target.texture, 'mip_level': 0, 'origin': (0, 0, 0)}, data,
	                           {'offset': 0, 'bytes_per_row': w * 16, 'rows_per_image': h}, (w, h, 1))
	return target


def _prepare(canvas, droplets, body, gloss, caustic, tint, wobble):
	px = float(canvas.px)
	height, width = canvas.shape
	light = canvas.light
	fine = float(smoothstep(35, 130, px))
	lx, ly, _ = light.toward
	flat = max(float(np.hypot(lx, ly)), 1e-3)
	ax, ay = lx / flat, ly / flat

	# --- the outline, pulled round by surface tension and a little uneven ---
	soft = max(min(0.22 * canvas.stroke, 0.016) * px, 0.5)
	sdf = water._signed(np.clip((nd.gaussian_filter(canvas.mask, soft) - 0.5) * max(soft * 2.2, 1) + 0.5, 0, 1))
	uneven = wobble * px * fine * (0.017 * canvas.noise(0.22, 3) + 0.006 * canvas.noise(0.085, 4))
	sdf = sdf + uneven * np.clip(1 - np.abs(sdf) / (0.12 * px), 0, 1)
	sdf = nd.gaussian_filter(sdf, max(0.004 * px, 0.45))
	half = max(canvas.stroke * px, 1.0)

	# --- the swell, solved small and scaled up ---
	scale = min(1.0, 140.0 / px)
	small = nd.zoom(sdf, scale, order=1) if scale < 1 else sdf
	u = water._swell(small > 0) / (scale * scale)
	if scale < 1:
		u = nd.map_coordinates(u, np.broadcast_arrays(np.linspace(0, u.shape[0] - 1, height)[:, None], np.linspace(0, u.shape[1] - 1, width)[None]), order=1)
	cap = 0.72 * half
	bead = np.sqrt(np.maximum(np.minimum(u, np.maximum(sdf, 0) * 2.4 * half), 0))
	bead = cap * np.tanh(bead / cap)
	bead = nd.gaussian_filter(bead, max(0.007 * px, 0.6))

	# Fields every bead shares: depth, local half-width, and the slope pointing outward and downhill
	gy, gx = np.gradient(bead * (1 + 0.07 * fine * canvas.noise(0.3, 5)))
	depth = sdf.copy()
	radius = np.full(canvas.shape, half, np.float32)
	sx, sy = -gx, -gy

	cover = np.clip(sdf + 0.5, 0, 1)
	figure_rows = np.nonzero((cover > 0.5).any(1))[0]
	top, foot = (figure_rows[0], figure_rows[-1]) if len(figure_rows) else (0, height - 1)
	v = np.broadcast_to(np.clip((np.arange(height, dtype=np.float32) - top) / max(foot - top, 1), 0, 1)[:, None], canvas.shape).copy()

	# shadow on the glass and the light focused into it, for the letters
	drop = 0.038 * px
	shadow = nd.gaussian_filter(nd.shift(cover, (-ay * drop, -ax * drop), order=1), max(0.022 * px, 0.7))
	thrown = np.clip((nd.shift(sdf, (-ay * half * 0.95, -ax * half * 0.95), order=1) - half * 0.42) / max(half * 0.5, 1), 0, 1)
	thrown = nd.gaussian_filter(thrown, max(0.014 * px, 0.6)) * np.clip(0.6 + 0.45 * canvas.noise(0.28, 15), 0.1, 1)

	# --- loose drops, each stamped in its own window ---
	sparks = np.zeros(canvas.shape, np.float32)
	loose = np.zeros(canvas.shape, bool)
	shapes = canvas.rng(19)
	for cx, cy, rx, ry, egg in water._place_drops(canvas, sdf, droplets):
		r = (rx + ry) / 2
		pad = int(r * 2.6) + 3
		y0, y1 = max(int(cy) - pad, 0), min(int(cy) + pad + 1, height)
		x0, x1 = max(int(cx) - pad, 0), min(int(cx) + pad + 1, width)
		window = (slice(y0, y1), slice(x0, x1))
		yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
		dx, dy = xx - cx, yy - cy
		wide = rx * (1 + egg * np.clip(dy / ry, -1, 1))
		angle = np.arctan2(dy, dx)
		p2, p3 = shapes.uniform(0, 2 * np.pi, 2)
		ripple = 1 + (0.04 + wobble * 0.08) * np.sin(2 * angle + p2) + wobble * 0.08 * np.sin(3 * angle + p3)
		rho = np.hypot(dx / wide, dy / ry) / ripple
		d = (1 - rho) * r
		mine = d > np.maximum(depth[window], -1.5)
		depth[window] = np.where(mine, d, depth[window])
		radius[window] = np.where(mine, r, radius[window])
		length = np.hypot(dx / wide ** 2, dy / ry ** 2) + 1e-6
		lean_out = np.minimum(rho, 1) * 2
		sx[window] = np.where(mine, lean_out * dx / wide ** 2 / length, sx[window])
		sy[window] = np.where(mine, lean_out * dy / ry ** 2 / length, sy[window])
		v[window] = np.where(mine, np.clip(0.5 + 0.6 * dy / ry, 0, 1), v[window])
		loose[window] |= mine

		def disc(ox_, oy_, size, blur):
			return np.clip((size - np.hypot(dx - ox_, dy - oy_)) / blur + 0.5, 0, 1)

		# one crisp point of sky on the shoulder that faces the light
		sparks[window] = np.maximum(sparks[window], disc(ax * r * 0.42, ay * r * 0.42, max(r * 0.19, 0.75), 1.0))
		shadow[window] = np.maximum(shadow[window], disc(-ax * r * 0.4, -ay * r * 0.4, r, max(r * 0.55, 1.2)))
		thrown[window] = np.maximum(thrown[window], 0.8 * disc(-ax * r * 0.95, -ay * r * 0.95, r * 0.45, max(r * 0.5, 1.2)))

	# --- where each part of the rim looks ---
	alpha_edge = np.clip(depth + 0.5, 0, 1)
	depth = np.maximum(depth, 0)
	t = np.clip(depth / radius, 0, 1)
	slope = np.hypot(sx, sy)
	ox, oy = sx / (slope + 1e-5), sy / (slope + 1e-5)
	toward = ox * ax + oy * ay

	# --- window glints: short, curved along the shoulder, only where the outline turns ---
	turns = -nd.laplace(nd.gaussian_filter(sdf, max(half * 0.55, 1.0))) * half
	score = turns + 0.015 * canvas.noise(0.2, 21)
	ys, xs = np.nonzero((np.abs(t - 0.36) < 0.07) & (toward > 0.82) & (cover > 0.9) & ~loose)
	taken = []
	pick = canvas.rng(23)
	for i in np.argsort(-score[ys, xs]):
		y, x = int(ys[i]), int(xs[i])
		if any((x - a) ** 2 + (y - b) ** 2 < (0.46 * px) ** 2 for a, b in taken):
			continue
		if score[y, x] < 0.045 or len(taken) >= int(round(2.2 * max(width / px, 1))):
			break
		taken.append((x, y))
		long = half * pick.uniform(0.5, 1.0)
		way = pick.choice((-1.0, 1.0))
		pad = int(long * 1.8) + 3
		window = (slice(max(y - pad, 0), min(y + pad + 1, height)), slice(max(x - pad, 0), min(x + pad + 1, width)))
		yy, xx = np.mgrid[window[0], window[1]].astype(np.float32)
		dx, dy = xx - x, yy - y
		along = (dy * ox[y, x] - dx * oy[y, x]) * way
		across = depth[window] - depth[y, x]
		near = np.hypot(dx, dy) < long * 2
		u_ = along / long
		thick = max(half * 0.23, 1.5) * np.sqrt(np.clip(1 - (2 * u_ - 0.1) ** 2 * 0.8, 0, 1)) * (1 - 0.45 * np.clip(u_ * 2, -0.5, 1))
		pane = np.clip(thick / 2 - np.abs(across) + 0.5, 0, 1) * np.clip((0.55 - np.abs(u_)) * long + 0.5, 0, 1)
		dot = np.clip(max(half * 0.085, 0.8) - np.hypot(along - long * 0.86, across) + 0.5, 0, 1)
		sparks[window] = np.maximum(sparks[window], np.maximum(pane, dot) * near * (toward[window] > 0.1) * ~loose[window])
	sparks *= alpha_edge

	lean = nd.gaussian_filter(toward * (1 - t) * alpha_edge, max(half * 0.45, 0.7))

	water_lin = water._linear([int(tint.lstrip('#')[i:i + 2], 16) / 255 for i in (0, 2, 4)])
	ink_lin = water._linear(canvas.ink)
	key = np.asarray(light.key, np.float32)
	sky = np.asarray(light.ambient, np.float32)
	day = 0.86 + 0.14 * light.level

	return dict(px=px, height=height, width=width, fine=fine, half=half, ax=ax, ay=ay, body=body, gloss=gloss,
	            caustic=caustic, level=float(light.level), overcast=float(light.overcast), water=water_lin, day=day,
	            ink=ink_lin, key=key, sky=sky, shadow=shadow, thrown=thrown, depth=depth, radius=radius, sx=sx, sy=sy,
	            v=v, loose=loose.astype(np.float32), turns=turns, sparks=sparks, lean=lean, alpha_edge=alpha_edge,
	            n17=canvas.noise(0.3, 17), n25=canvas.noise(0.24, 25))


def _render(engine, canvas, droplets, body, gloss, caustic, tint, wobble):
	p = _prepare(canvas, droplets, body, gloss, caustic, tint, wobble)
	a = _pack(engine, 'watergpu~a', p['depth'], p['radius'], p['sx'], p['sy'])
	b = _pack(engine, 'watergpu~b', p['v'], p['loose'], p['shadow'], p['thrown'])
	c = _pack(engine, 'watergpu~c', p['turns'], p['sparks'], p['lean'], p['alpha_edge'])
	d = _pack(engine, 'watergpu~d', p['n17'], p['n25'], np.zeros_like(p['v']), np.zeros_like(p['v']))
	uniform = gpu._u(
		p['width'], p['height'], p['px'], p['fine'],
		p['half'], body, gloss, caustic,
		p['ax'], p['ay'], p['level'], p['overcast'],
		*p['water'], p['day'],
		*p['ink'], 1 - p['fine'],
		*p['key'], 0.0,
		*p['sky'], 0.0,
	)
	encoder = engine.begin()
	out = engine.target('watergpu~out', p['width'], p['height'], 'rgba8unorm')
	engine.draw(encoder, 'watershade', out, textures=(a, b, c, d), uniform=uniform)
	raw = engine.read8(encoder, out)
	return raw.astype(np.float32) / 255.0


gpu._PROGRAMS['watershade'] = _SHADE


def render_gpu(canvas, droplets=0.5, body=0.5, gloss=0.7, caustic=0.7, tint='#62a9ea', wobble=0.4) -> np.ndarray:
	"""`water.render` on the GPU (same result, premultiplied RGBA float H x W x 4); needs an adapter."""
	engine = gpu.engine()
	if engine is None:
		raise RuntimeError('no wgpu adapter')
	with engine.lock:
		return _render(engine, canvas, droplets, body, gloss, caustic, tint, wobble)
