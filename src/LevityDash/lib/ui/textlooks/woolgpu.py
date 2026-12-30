"""`wool` on the GPU: the stitch lighting, occlusion, sheen and colour in WGSL; the knitting stays CPU.

See `gpu.py` for the substrate. What stays on the CPU for wool, and why: the stitch sprites (32 turns x 3 variants of a
plied-yarn height sprite), the scattered placement, the greedy packing and neighbour relaxation (cKDTree), the stamping
depth buffer, the pompoms, the dark yarn mat and the edge roll are shape work built from the look's seeded rng stream;
the stray fibres are a small seeded loop that overlays single pixels in order; the shadow and final sRGB roll-off are
the same in every look. The GPU takes the per-pixel lighting of the full 2x (or finer) working picture: the two blurred
height fields and their normals, diffuse and fill light, occlusion, the velvet rim and the night tint. It returns the
linear-light premultiplied picture the CPU has reached just before the fibres, so the rest is unchanged.

`render_gpu(canvas, **settings)` has the same result and contract as `wool.render` (premultiplied RGBA float, H x W x 4).
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as nd

from . import gpu, over, smoothstep, wool

__all__ = ['render_gpu']


_WOOL_LIGHT = """
struct U { a: vec4<f32>, b: vec4<f32>, c: vec4<f32>, d: vec4<f32>, e: vec4<f32>, f: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tAttrs: texture_2d<f32>;
@group(0) @binding(2) var tZs: texture_2d<f32>;
@group(0) @binding(3) var tWide: texture_2d<f32>;
fn h(t: texture_2d<f32>, size: vec2<i32>, x: i32, y: i32) -> f32 {
    let cx = clamp(x, 0, size.x - 1);
    let cy = clamp(y, 0, size.y - 1);
    return textureLoad(t, vec2<i32>(cx, cy), 0).r;
}
fn grad(t: texture_2d<f32>, p: vec2<i32>, size: vec2<i32>) -> vec2<f32> {
    var gx = 0.0;
    var gy = 0.0;
    if (p.x == 0) { gx = h(t, size, 1, p.y) - h(t, size, 0, p.y); }
    else if (p.x == size.x - 1) { gx = h(t, size, p.x, p.y) - h(t, size, p.x - 1, p.y); }
    else { gx = 0.5 * (h(t, size, p.x + 1, p.y) - h(t, size, p.x - 1, p.y)); }
    if (p.y == 0) { gy = h(t, size, p.x, 1) - h(t, size, p.x, 0); }
    else if (p.y == size.y - 1) { gy = h(t, size, p.x, p.y) - h(t, size, p.x, p.y - 1); }
    else { gy = 0.5 * (h(t, size, p.x, p.y + 1) - h(t, size, p.x, p.y - 1)); }
    return vec2<f32>(gx, gy);
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let size = vec2<i32>(textureDimensions(tAttrs));
    let across = u.a.x;
    let toward = u.b.xyz;
    let night = u.b.w;
    let overcast = u.c.x;
    let level = u.c.y;
    let key = u.d.rgb;
    let sky = u.e.rgb;
    let ink = u.f.rgb;
    let attrs = textureLoad(tAttrs, p, 0);
    let z = attrs.r;
    let tone = attrs.g;
    let shade = attrs.b;
    let cover = attrs.a;
    let zs = textureLoad(tZs, p, 0).r;
    let wide = textureLoad(tWide, p, 0).r;
    let g = grad(tZs, p, size);
    let steep = 1.15;
    let normal = normalize(vec3<f32>(-g.x * steep, -g.y * steep, 1.0));
    let strength = 1.35 * (1.0 - 0.6 * overcast) * (1.0 - 0.30 * night);
    let ndl = dot(normal, toward);
    let diffuse = clamp((ndl + 0.55) / 1.55, 0.0, 1.0);
    let occlusion = clamp(1.0 - 3.4 * max(wide - z, 0.0) / (across * 0.5), 0.10, 1.0);
    let deep = clamp(1.0 - 1.8 * max(0.55 * across - z, 0.0) / across, 0.35, 1.0);
    let occ = occlusion * deep;
    let fill = (0.42 + 0.38 * overcast) * (0.7 + 0.3 * normal.z) + 0.06 * night;
    let albedo = ink * tone * exp(shade);
    var colour = albedo * (key * (strength * diffuse) + sky * fill) * occ;
    let rim = pow(clamp(1.0 - normal.z, 0.0, 1.0), 2.0);
    colour += albedo * (key * 0.25 + sky * 0.45) * (rim * (0.6 + 0.4 * level));
    if (night > 0.0) {
        let grey = dot(colour, vec3<f32>(0.3, 0.55, 0.15));
        colour = colour + (grey * vec3<f32>(0.8, 1.0, 1.3) - colour) * 0.20 * night;
        colour *= 1.0 + 0.16 * night;
    }
    return vec4<f32>(colour * cover, cover);
}
"""

gpu._PROGRAMS['woollight'] = _WOOL_LIGHT


def _render(engine, canvas, chunk, fuzz, twist):
	light = canvas.light
	k = max(2, int(np.ceil(110 / canvas.px)))
	px = canvas.px * k
	height, width = canvas.shape[0] * k, canvas.shape[1] * k
	d = nd.zoom(canvas.distance, k, order=1, grid_mode=True, mode='nearest').astype(np.float32)
	rng = canvas.rng(21)
	stroke = canvas.stroke

	# --- where the stitches go: exactly as `wool.render` ----------------------------------------------------------
	target = (0.072 + 0.06 * chunk) * (1 + 0.45 * (1 - smoothstep(40, 130, canvas.px)))
	rows = int(np.clip(round(2 * stroke / target), 2, 5))
	pitch = 2 * stroke / rows
	pitch_px = pitch * px
	depth = -d
	poms = []
	labels, _ = nd.label(canvas.mask > 0.5)
	for lab, sl in enumerate(nd.find_objects(labels), 1):
		h_, w_ = sl[0].stop - sl[0].start, sl[1].stop - sl[1].start
		comp = labels[sl] == lab
		if max(h_, w_) < 0.30 * canvas.px and 0.6 < h_ / max(w_, 1) < 1.6 and comp.sum() > 0.6 * h_ * w_ and nd.binary_fill_holes(comp).sum() <= comp.sum() * 1.05:
			poms.append(((sl[0].start + sl[0].stop) / 2 * k, (sl[1].start + sl[1].stop) / 2 * k, 0.5 * min(h_, w_) * k * 1.08))
	if poms:
		yy_, xx_ = np.mgrid[0:height, 0:width].astype(np.float32)
		for cy, cx, radius in poms:
			depth = np.where(np.hypot(yy_ - cy, xx_ - cx) < radius * 1.25, -1.0, depth)
	levels = [(r + 0.5) * pitch for r in range((rows + 1) // 2)]
	spots = wool._Spots(pitch_px * 1.6)
	along = pitch_px * 1.0
	points = []
	for level in levels:
		ys, xs = np.nonzero(np.abs(depth - level) < 0.55 / px)
		if len(ys) == 0:
			continue
		for i in np.lexsort((xs, ys)):
			if spots.take(xs[i], ys[i], along):
				points.append((ys[i], xs[i], level))
	step = max(1, int(along / 5))
	ys, xs = np.nonzero(depth[::step, ::step] > 0.12 * pitch)
	ys, xs = ys * step, xs * step
	for i in np.lexsort((xs, ys)):
		if spots.take(xs[i], ys[i], along * 0.82):
			points.append((ys[i], xs[i], depth[ys[i], xs[i]]))
	points = np.array(points, np.float32).reshape(-1, 3)
	if len(points) > 2:
		from scipy.spatial import cKDTree
		gy_, gx_ = np.gradient(nd.gaussian_filter(depth, 0.01 * px))
		pos = points[:, :2].copy()
		for _ in range(10):
			tree = cKDTree(pos)
			pairs = tree.query_pairs(along * 1.5, output_type='ndarray')
			if len(pairs):
				delta = pos[pairs[:, 0]] - pos[pairs[:, 1]]
				dist = np.maximum(np.hypot(delta[:, 0], delta[:, 1]), 1e-3)
				push = (np.maximum(along - dist, 0) / dist * 0.35)[:, None] * delta
				np.add.at(pos, pairs[:, 0], push)
				np.add.at(pos, pairs[:, 1], -push)
			yi = np.clip(pos[:, 0].astype(int), 0, height - 1)
			xi = np.clip(pos[:, 1].astype(int), 0, width - 1)
			err = depth[yi, xi] - points[:, 2]
			step_ = np.stack((gy_[yi, xi], gx_[yi, xi]), -1)
			step_ /= np.maximum(np.hypot(step_[:, 0], step_[:, 1]), 1e-6)[:, None]
			pos -= step_ * np.clip(err, -pitch_px, pitch_px)[:, None] * 0.6
		points[:, 0] = np.clip(pos[:, 0], 0, height - 1)
		points[:, 1] = np.clip(pos[:, 1], 0, width - 1)
	n = len(points)
	iy, ix = points[:, 0].astype(int), points[:, 1].astype(int)

	smooth = nd.gaussian_filter(d, 0.012 * px)
	gy, gx = np.gradient(smooth)
	sigma = 0.035 * px
	jxx, jyy, jxy = (nd.gaussian_filter(a, sigma) for a in (gx * gx, gy * gy, gx * gy))
	normal_angle = 0.5 * np.arctan2(2 * jxy, jxx - jyy)
	tangent = normal_angle + np.pi / 2
	tx, ty = np.cos(tangent)[iy, ix], np.sin(tangent)[iy, ix]
	flip = (ty < -0.2) | ((np.abs(ty) <= 0.2) & (tx < 0))
	tx, ty = np.where(flip, -tx, tx), np.where(flip, -ty, ty)
	angle = np.arctan2(ty, tx) + rng.normal(0, 0.025, n)
	ai = np.round(angle / (2 * np.pi) * wool._ANGLES).astype(int) % wool._ANGLES
	variant = rng.integers(0, wool._VARIANTS, n)

	# --- the depth buffer ---
	length = pitch_px * 1.50
	across = pitch_px * 1.18
	sprite_h, sprite_t, sprite_c, half = wool._sprites(canvas.rng(22), length, across, twist)
	z_buf = np.zeros((height, width), np.float32)
	tone = np.ones((height, width), np.float32)
	cover = np.zeros((height, width), np.float32)
	shade = np.zeros((height, width), np.float32)
	leg_dir = np.zeros((height, width), np.float32)
	lumps = nd.gaussian_filter(rng.standard_normal((height, width)).astype(np.float32), 0.012 * px)
	lumps /= lumps.std() + 1e-6
	body = smoothstep(0.004, -0.010, d)
	mat_z = body * (0.55 * across * 0.30 + lumps * across * 0.03)
	mat_cover = smoothstep(0.010, -0.006, d)
	z_buf[:] = np.where(mat_cover > 0, mat_z, 0)
	cover[:] = mat_cover
	shade[:] = -0.45 * mat_cover
	value = np.exp(rng.normal(0, 0.10, n))
	floor = rng.uniform(0.0, 0.12, n) * across
	for i in range(n):
		sh, st, sc = sprite_h[ai[i], variant[i]], sprite_t[ai[i], variant[i]], sprite_c[ai[i], variant[i]]
		y0, x0 = iy[i] - half, ix[i] - half
		ya, xa = max(y0, 0), max(x0, 0)
		yb, xb = min(y0 + sh.shape[0], height), min(x0 + sh.shape[1], width)
		if ya >= yb or xa >= xb:
			continue
		sh, st, sc = sh[ya - y0:yb - y0, xa - x0:xb - x0], st[ya - y0:yb - y0, xa - x0:xb - x0], sc[ya - y0:yb - y0, xa - x0:xb - x0]
		top = sh + floor[i] + across * 0.20
		win = (slice(ya, yb), slice(xa, xb))
		wins = (sc > 0.5) & (top > z_buf[win])
		z_buf[win] = np.where(wins, top, z_buf[win])
		tone[win] = np.where(wins, st, tone[win])
		shade[win] = np.where(wins, np.log(value[i]), shade[win])
		cover[win] = np.maximum(cover[win], sc)

	# --- pompoms ---
	for cy, cx, radius in poms:
		r0, r1, c0, c1 = max(int(cy - radius * 1.6), 0), min(int(cy + radius * 1.6), height), max(int(cx - radius * 1.6), 0), min(int(cx + radius * 1.6), width)
		yy_, xx_ = np.mgrid[r0:r1, c0:c1].astype(np.float32)
		rr = np.hypot(yy_ - cy, xx_ - cx) / radius
		theta = np.arctan2(yy_ - cy, xx_ - cx)
		table = rng.random(90).astype(np.float32)
		streak = np.interp((theta / (2 * np.pi) % 1) * 90, np.arange(91), np.append(table, table[0]))
		fib = 0.65 * streak + 0.35 * rng.random(rr.shape).astype(np.float32)
		cov = np.clip((1 - rr + 0.10 * (fib - 0.5)) * radius / 2.2 + 0.5, 0, 1)
		dome = np.sqrt(np.clip(1 - rr * rr, 0, 1))
		top = dome * radius * 0.85 + radius * 0.10 * (fib - 0.5) + across * 0.2
		win = (slice(r0, r1), slice(c0, c1))
		wins = (cov > 0.3) & (top > z_buf[win])
		z_buf[win] = np.where(wins, top, z_buf[win])
		tone[win] = np.where(wins, (0.62 + 0.75 * fib) * (0.55 + 0.45 * dome), tone[win])
		shade[win] = np.where(wins, 0.0, shade[win])
		cover[win] = np.maximum(cover[win], cov)

	lump_d = d + lumps * 0.0045
	roll = np.sqrt(np.clip((0.014 - lump_d) / 0.040, 0, 1)).astype(np.float32)
	edge = np.clip((0.011 - lump_d) * px * 0.35, 0, 1).astype(np.float32)
	cover = cover * edge
	z_buf = z_buf * roll

	# --- GPU: the two blurred height fields and the lighting chain -------------------------------------------------
	attrs = np.stack((z_buf, tone, shade, cover), -1).astype(np.float32)
	txAttr = engine.upload_rgba('wool~attrs', attrs)
	txZ = engine.upload('wool~z', z_buf)
	enc = engine.begin()
	zs = engine.blur(enc, txZ, 'wool~zs', 0.55 * k)
	wide = engine.blur(enc, txZ, 'wool~wide', 0.030 * px)

	toward = np.array(light.toward, np.float32)
	toward = toward / np.linalg.norm(toward)
	key = np.array(light.key, np.float32)
	sky = np.array(light.ambient, np.float32)
	night = 1 - light.level
	ink = wool._linear(canvas.ink) * 0.92

	target = engine.target('wool~lit', width, height)
	engine.draw(enc, 'woollight', target, textures=(txAttr, zs, wide),
	            uniform=gpu._u(
		            across, 0.0, 0.0, 0.0,
		            *toward, night,
		            light.overcast, light.level, 0.0, 0.0,
		            *key, 0.0,
		            *sky, 0.0,
		            *ink, 0.0))
	picture = engine.read_rgba(enc, target)
	strength = 1.35 * (1 - 0.6 * light.overcast) * (1 - 0.30 * night)

	# --- stray fibres: exactly as `wool.render` (same rng continuation) --------------------------------------------
	seeds_y, seeds_x, seeds_h, seeds_len = [], [], [], []
	grad_y, grad_x = np.gradient(nd.gaussian_filter(d, 0.01 * px))
	norm = np.hypot(grad_x, grad_y) + 1e-9
	rim_band = np.nonzero((cover > 0.5) & (d > -0.014))
	wanted = int(fuzz * len(rim_band[0]) / max(px * 0.0045, 1.0))
	if wanted > 0 and len(rim_band[0]):
		pick = rng.integers(0, len(rim_band[0]), wanted)
		py0, px0 = rim_band[0][pick], rim_band[1][pick]
		seeds_y.append(py0.astype(np.float32)); seeds_x.append(px0.astype(np.float32))
		seeds_h.append(np.arctan2(grad_y[py0, px0] / norm[py0, px0], grad_x[py0, px0] / norm[py0, px0]) + rng.normal(0, 0.7, wanted))
		seeds_len.append(rng.uniform(0.02, 0.075, wanted) * px)
	surface = np.nonzero(cover > 0.8)
	wanted = int(fuzz * len(surface[0]) / max((px * 0.012) ** 2, 1.0))
	if wanted > 0 and len(surface[0]):
		pick = rng.integers(0, len(surface[0]), wanted)
		seeds_y.append(surface[0][pick].astype(np.float32)); seeds_x.append(surface[1][pick].astype(np.float32))
		seeds_h.append(rng.uniform(0, 2 * np.pi, wanted))
		seeds_len.append(rng.uniform(0.012, 0.035, wanted) * px)
	for cy, cx, radius in poms:
		wanted = int(fuzz * 160) + 20
		seeds_y.append((cy + np.sin(h_ := rng.uniform(0, 2 * np.pi, wanted)) * radius * rng.uniform(0.6, 1.0, wanted)).astype(np.float32))
		seeds_x.append((cx + np.cos(h_) * radius * rng.uniform(0.6, 1.0, wanted)).astype(np.float32))
		seeds_h.append(h_ + rng.normal(0, 0.35, wanted))
		seeds_len.append(rng.uniform(0.02, 0.07, wanted) * px)
	if seeds_y:
		fy, fx = np.concatenate(seeds_y), np.concatenate(seeds_x)
		head, flen = np.concatenate(seeds_h), np.concatenate(seeds_len)
		count = len(fy)
		curl = rng.normal(0, 0.55, count)
		steps = 8
		fibre = wool._linear(canvas.ink) * (key * strength * 0.40 + sky * 0.62) * 1.15
		py_, px_ = fy.copy(), fx.copy()
		for st in range(steps):
			head = head + curl * 0.32
			py_ = py_ + np.sin(head) * flen / steps
			px_ = px_ + np.cos(head) * flen / steps
			qy, qx = np.round(py_).astype(int), np.round(px_).astype(int)
			ok = (qy >= 0) & (qy < height) & (qx >= 0) & (qx < width)
			alpha = 0.50 * (1 - st / steps * 0.75)
			bright = (0.7 + 0.6 * rng.random(count)).astype(np.float32)[ok, None]
			layer = np.concatenate((fibre[None] * bright * alpha, np.full((ok.sum(), 1), alpha, np.float32)), -1)
			picture[qy[ok], qx[ok]] = layer + picture[qy[ok], qx[ok]] * (1 - alpha)
		picture[..., :3] = np.minimum(picture[..., :3], picture[..., 3:])

	out = picture.reshape(canvas.shape[0], k, canvas.shape[1], k, 4).mean((1, 3))

	pxs = canvas.px
	cov = out[..., 3]
	cast = nd.gaussian_filter(nd.shift(cov, (0.030 * pxs, 0.004 * pxs), order=1), 0.024 * pxs) * 0.55
	touch = nd.gaussian_filter(nd.shift(cov, (0.008 * pxs, 0), order=1), 0.008 * pxs) * 0.32
	shadow = np.zeros_like(out)
	shadow[..., 3] = 1 - (1 - cast) * (1 - touch)
	out = over(out, shadow)

	a = out[..., 3:]
	rgb = out[..., :3] / np.maximum(a, 1e-5)
	rgb = np.where(rgb > 0.6, 0.6 + 0.4 * np.tanh((rgb - 0.6) / 0.4), rgb)
	return np.concatenate((wool._srgb(rgb) * a, a), -1).astype(np.float32)


def render_gpu(canvas, chunk=0.5, fuzz=0.5, twist=0.6) -> np.ndarray:
	"""`wool.render` on the GPU (same result, premultiplied RGBA float H x W x 4); needs an adapter."""
	engine = gpu.engine()
	if engine is None:
		raise RuntimeError('no wgpu adapter')
	with engine.lock:
		return _render(engine, canvas, chunk, fuzz, twist)
