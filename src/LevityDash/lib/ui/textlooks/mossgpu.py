"""`moss` on the GPU: the per-leaf lighting, occlusion, translucency and colour in WGSL; the shoots stay CPU.

See `gpu.py` for the substrate. What stays on the CPU for moss, and why: the cushion height field, the thousands of
seeded shoot sprites and their depth buffer, the scattered planting points, the pillow shadow and the soft blurs
(`moss._blur` has its own half-size pyramid) are shape work over the text, and the dew, spore stalks and mushrooms are
small seeded round things that write over the picture in order. They are prepared with the look's own rng stream exactly
as `moss.render` does, handed over as float textures, and the per-pixel lighting of the covered samples runs in WGSL.
The GPU returns the same linear-light premultiplied picture `moss.render` has reached just before its dew pass, so the
seeded dew, spores, mushrooms, downsample and shadow stay CPU-side and the result matches the CPU look.

`render_gpu(canvas, **settings)` has the same result and contract as `moss.render` (premultiplied RGBA float, H x W x 4).
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as nd

from . import gpu, moss, over, smoothstep

__all__ = ['render_gpu']


_MOSS_LIGHT = """
struct U {
    a: vec4<f32>, b: vec4<f32>, c: vec4<f32>, d: vec4<f32>, e: vec4<f32>, f: vec4<f32>,
    g: vec4<f32>, h: vec4<f32>, i: vec4<f32>, j: vec4<f32>, k: vec4<f32>,
};
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tAttrs: texture_2d<f32>;
@group(0) @binding(2) var tFactor: texture_2d<f32>;
@group(0) @binding(3) var tNormal: texture_2d<f32>;
@group(0) @binding(4) var tShade: texture_2d<f32>;
@group(0) @binding(5) var tDepth: texture_2d<f32>;
@group(0) @binding(6) var tFine: texture_2d<f32>;
@group(0) @binding(7) var tCushion: texture_2d<f32>;
@group(0) @binding(8) var tCushionBlur: texture_2d<f32>;
@group(0) @binding(9) var tD: texture_2d<f32>;
@group(0) @binding(10) var tAlpha: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let px = u.a.x;
    let shootLen = u.a.y;
    let small = u.a.z;
    let wet = u.a.w;
    let toward = u.b.xyz;
    let night = u.b.w;
    let overcast = u.c.x;
    let glow = u.c.y;
    let deep = u.d.rgb;
    let body = u.e.rgb;
    let young = u.f.rgb;
    let key = u.g.rgb;
    let sky = u.h.rgb;
    let through = u.i.rgb;
    let ink = u.j.rgb;
    let strength = u.k.x;
    let alpha = textureLoad(tAlpha, p, 0).r;
    let attrs = textureLoad(tAttrs, p, 0);
    let tip = attrs.r;
    let side = attrs.g;
    let shoot = attrs.b;
    let patchV = attrs.a;
    let fac = textureLoad(tFactor, p, 0);
    let n = textureLoad(tNormal, p, 0).xyz;
    let shade = textureLoad(tShade, p, 0).r;
    let depth = textureLoad(tDepth, p, 0).r;
    let fine = textureLoad(tFine, p, 0).r;
    let cushion = textureLoad(tCushion, p, 0).r;
    let cushionBlur = textureLoad(tCushionBlur, p, 0).r;
    let d = textureLoad(tD, p, 0).r;

    let between = clamp(1.0 - max(fine - depth, 0.0) / (shootLen * 0.95), 0.0, 1.0);
    var hollow = clamp(1.0 + (cushion - cushionBlur) / (0.018 * px), 0.15, 1.18);
    hollow = 1.0 - (1.0 - hollow) * smoothstep(0.004, 0.035, -d);
    var occlusion = (0.16 + 0.84 * pow(between, 1.6)) * (0.22 + 0.78 * hollow);
    let fringe = smoothstep(-0.05, -0.004, d);
    occlusion += (0.55 - occlusion) * 0.35 * fringe * select(0.0, 1.0, occlusion < 0.55);

    let t = clamp(tip, 0.0, 1.0);
    var albedo: vec3<f32>;
    if (t < 0.55) {
        albedo = deep + (body - deep) * smoothstep(0.0, 0.6, t);
    } else {
        albedo = body + (young - body) * smoothstep(0.6, 1.0, t);
    }
    albedo *= 1.0 + clamp(patchV, -2.0, 2.0) * vec3<f32>(0.17, 0.05, -0.10);
    albedo *= fac.rgb;
    albedo *= 1.0 + 0.16 * side - 0.10 * select(0.0, 1.0, abs(side) < 0.25);
    albedo *= 0.45 + 0.55 * ink;

    let ndl = dot(n, toward);
    let diffuse = pow(clamp((ndl + 0.25) / 1.25, 0.0, 1.0), 1.5) * (1.0 - 0.7 * shade);
    let fill = (0.34 + 0.38 * overcast) * (0.75 + 0.45 * clamp(-n.y * 0.7 + n.z * 0.5, 0.0, 1.0)) + 0.08 * night;
    var colour = albedo * (key * (strength * diffuse) + sky * fill) * occlusion;
    let away = fac.a;
    let low = 1.0 - toward.z;
    let amount = t * t * (0.05 + fringe * away * (0.14 + 0.55 * low)) * (1.0 - 0.6 * overcast) * (1.0 - 0.5 * night);
    colour += through * key * (amount * between);
    let halfv = normalize(toward + vec3<f32>(0.0, 0.0, 1.0));
    colour += key * (pow(clamp(dot(n, halfv), 0.0, 1.0), 18.0) * t * between * 0.10 * wet * (1.0 - overcast));
    if (night > 0.0) {
        let grey = dot(colour, vec3<f32>(0.25, 0.65, 0.1));
        let cool = grey * vec3<f32>(0.48, 1.20, 0.82);
        colour = colour + (cool - colour) * 0.22 * night;
        colour *= 1.0 + 0.12 * night - 0.62 * night * glow;
    }
    colour *= 1.0 + 0.55 * small;
    if (shoot < 0.5) { colour *= 0.85; }
    return vec4<f32>(colour * alpha, alpha);
}
"""

gpu._PROGRAMS['mosslight'] = _MOSS_LIGHT


def _render(engine, canvas, wet, fuzz, spores, glow):
	light = canvas.light
	k = max(2, int(np.ceil(160 / canvas.px)))
	px = canvas.px * k
	height, width = canvas.shape[0] * k, canvas.shape[1] * k
	if k in (2, 4):
		d = moss._double(canvas.distance) if k == 2 else moss._double(moss._double(canvas.distance))
	else:
		d = nd.zoom(canvas.distance, k, order=1, grid_mode=True, mode='nearest').astype(np.float32)
	small = 1 - smoothstep(45, 170, canvas.px)
	coarse = 1 + 0.9 * small
	rng = canvas.rng(11)
	stroke = canvas.stroke
	cushion = moss._cushion(d, px, stroke, canvas.rng(12))

	# --- planting: exactly as `moss.render` -----------------------------------------------------------------------
	length = px * (0.022 + 0.018 * fuzz) * coarse * (0.9 + 0.1 * wet)
	leaf = max(px * 0.0050 * coarse * (0.85 + 0.15 * wet), 0.8)
	(oy, ox, oz, ot, os_, olx, oly), starts, sizes, tilts, turns, kinds = moss._sprites(canvas.rng(13), length, leaf, (1 - wet) ** 1.3 * 0.75)
	spacing = px * 0.021 * coarse
	edge = -min(length / px * 0.45, stroke * 0.5)
	lumps = moss._noise((height, width), 0.07 * px, canvas.rng(18))
	grown = d - np.clip(lumps, -1.6, 1.6).astype(np.float32) * 0.0045
	grown -= np.clip(moss._noise((height, width), 0.036 * px, canvas.rng(19)), -1.5, 1.5).astype(np.float32) * 0.0055
	y1, x1 = moss._scatter(grown < edge, spacing, rng)
	y2, x2 = moss._scatter((grown < edge + 0.012) & (grown > edge - 0.010), spacing * 1.12, rng)
	ys, xs = np.concatenate((y1, y2)), np.concatenate((x1, x2))
	n = len(ys)
	iy, ix = ys.astype(int), xs.astype(int)

	soft = moss._blur(cushion, 0.010 * px)
	gy, gx = np.gradient(soft)
	normal = moss._unit(np.stack((-gx, -gy, np.ones_like(gx)), -1)).astype(np.float32)
	axis = normal[iy, ix].copy()
	ey, ex = np.gradient(moss._blur(d, 0.012 * px))
	outward_field = moss._unit(np.stack((ex, ey), -1))
	outward = outward_field[iy, ix]
	rim = smoothstep(edge - 0.035, edge, grown[iy, ix])[:, None]
	star = (np.arange(n) >= len(y1)) | (rng.random(n) < rim[:, 0] * 0.9)
	axis[:, :2] += outward * rim * np.where(star, 1.15, 0.6)[:, None]
	axis += rng.normal(0, 0.30, (n, 3))
	axis[:, 1] -= 0.12
	axis[:, 2] = np.abs(axis[:, 2]) + 0.05
	axis = moss._unit(axis)
	tilt = np.arccos(np.clip(axis[:, 2], -1, 1))
	ti = np.clip(np.round(tilt / 0.45), 0, tilts - 1).astype(int)
	ai = np.round(np.arctan2(axis[:, 1], axis[:, 0]) / (2 * np.pi) * turns).astype(int) % turns
	which = (star * tilts * turns + ti * turns + ai) * kinds + rng.integers(0, kinds, n)
	foot = cushion[iy, ix] + rng.uniform(-0.6, 0.5, n) * length

	count = sizes[which]
	owner = np.repeat(np.arange(n), count)
	sample = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count) + np.repeat(starts[which], count)
	row = iy[owner] + oy[sample]
	col = ix[owner] + ox[sample]
	inside = (row >= 0) & (row < height) & (col >= 0) & (col < width)
	owner, sample, cell = owner[inside], sample[inside], (row * width + col)[inside]
	z = (foot[owner] + oz[sample]).astype(np.float32)
	order = np.argsort(z)
	top = np.full(height * width, -1, np.int64)
	top[cell[order]] = order
	top = top.reshape(height, width)

	mat = smoothstep(edge + 0.006, edge - 0.012, grown)
	seen = top >= 0
	hit = top[seen]
	who, what = owner[hit], sample[hit]
	depth = np.where(mat > 0, cushion - length * 0.25, 0).astype(np.float32)
	depth[seen] = z[hit]

	alpha = np.maximum(seen.astype(np.float32), mat)
	covered = np.flatnonzero(alpha > 0)
	shoot = seen.ravel()[covered]

	def at(field):
		return field.reshape((height * width,) + field.shape[2:]).take(covered, 0)

	def of_shoots(values, rest):
		out = np.full((len(covered),) + values.shape[1:], rest, np.float32)
		out[shoot] = values
		return out

	tip = of_shoots(ot[what], 0.25)
	side = of_shoots(os_[what], 0.0)

	# --- light's seeded inputs, prepared exactly as `moss.render` -------------------------------------------------
	value = np.exp(rng.normal(0, 0.16, n))
	warm = rng.normal(0, 0.09, n)

	toward = np.array(light.toward, np.float32)
	toward = toward / np.linalg.norm(toward)
	normal_at = at(normal)
	n_px = normal_at.copy()
	lean = axis[who].astype(np.float32)
	lay = np.stack((olx[what], oly[what], np.zeros(len(what), np.float32)), -1)
	n_px[shoot] = moss._unit(normal_at[shoot] * 1.25 + lean * 0.35 + lay * (0.2 + 0.6 * ot[what])[:, None]).astype(np.float32)
	ndl = n_px @ toward

	low_cushion = moss._half(cushion)
	shade = np.zeros_like(low_cushion)
	flat = np.hypot(toward[0], toward[1])
	if flat > 0.05:
		for step in (0.018, 0.035, 0.06, 0.095):
			far = step * px
			moved = nd.shift(low_cushion, (-toward[1] / flat * far / 2, -toward[0] / flat * far / 2), order=1, mode='constant')
			np.maximum(shade, smoothstep(0, 0.035 * px, moved - low_cushion - far * toward[2] / flat), out=shade)
		shade = moss._blur(shade, 0.004 * px)
	shade = moss._full(shade, (height, width))

	fine = moss._blur(depth, 0.011 * px)
	cushion_blur = moss._blur(cushion, 0.032 * px)

	deep = moss._linear('#0c2e11') * wet + moss._linear('#332712') * (1 - wet)
	body = moss._linear('#2a6b1b') * wet + moss._linear('#86692f') * (1 - wet)
	young = moss._linear('#aedb52') * wet + moss._linear('#d8c286') * (1 - wet)
	patch = at(moss._noise((height, width), 0.16 * px, canvas.rng(14), 2))
	value_factor = np.stack((value * (1 + warm), value, value * (1 - warm)), -1)[who]
	factor = of_shoots(value_factor, 1.0)
	fringe_away = np.clip(0.55 - (normal_at[:, :2] @ toward[:2]) * 0.8, 0, 1)
	inn = moss._linear(canvas.ink)

	key = np.array(light.key, np.float32)
	sky = np.array(light.ambient, np.float32)
	night = 1 - light.level
	strength = 2.3 * (1 - 0.65 * light.overcast) * (1 - 0.30 * night)
	through = moss._linear('#a2df30') * wet + moss._linear('#c9a53c') * (1 - wet)

	# --- pack the per-sample fields into full textures for the lighting pass ----------------------------------------
	N = height * width
	attrs = np.zeros((N, 4), np.float32)
	attrs[covered, 0] = tip
	attrs[covered, 1] = side
	attrs[covered, 2] = shoot
	attrs[covered, 3] = patch
	fac = np.ones((N, 4), np.float32)
	fac[:, 3] = 0.0
	fac[covered, :3] = factor
	fac[covered, 3] = fringe_away
	norm_full = normal.reshape(N, 3).copy()
	norm_full[covered] = n_px
	shade_full = shade.reshape(N)
	fine_full = np.zeros(N, np.float32)
	fine_full[covered] = fine.reshape(N).take(covered)
	cb_full = cushion_blur.reshape(N)
	alpha_full = alpha.reshape(N)

	txAttrs = engine.upload_rgba('moss~attrs', attrs.reshape(height, width, 4))
	txFactor = engine.upload_rgba('moss~factor', fac.reshape(height, width, 4))
	txNormal = engine.upload_rgba('moss~normal', norm_full.reshape(height, width, 3))
	txShade = engine.upload('moss~shade', shade_full.reshape(height, width))
	txDepth = engine.upload('moss~depth', depth)
	txFine = engine.upload('moss~fine', fine_full.reshape(height, width))
	txCushion = engine.upload('moss~cushion', cushion.astype(np.float32))
	txCB = engine.upload('moss~cb', cb_full.reshape(height, width))
	txD = engine.upload('moss~d', d.astype(np.float32))
	txAlpha = engine.upload('moss~alpha', alpha_full.reshape(height, width))

	enc = engine.begin()
	target = engine.target('moss~lit', width, height)
	engine.draw(enc, 'mosslight', target,
	            textures=(txAttrs, txFactor, txNormal, txShade, txDepth, txFine, txCushion, txCB, txD, txAlpha),
	            uniform=gpu._u(
		            px, length, small, wet,
		            *toward, night,
		            light.overcast, glow, 0.0, 0.0,
		            *deep, 0.0,
		            *body, 0.0,
		            *young, 0.0,
		            *key, 0.0,
		            *sky, 0.0,
		            *through, 0.0,
		            *inn, 0.0,
		            strength, 0.0, 0.0, 0.0))
	picture = engine.read_rgba(enc, target)

	# --- the small things, exactly as `moss.render` ---------------------------------------------------------------
	side_light = np.array(toward[:2]) / max(flat, 1e-3)
	daylight = (key * strength * 0.55 + sky * (0.5 + 0.2 * night)).astype(np.float32)

	# --- dew ---
	dew = smoothstep(0.45, 0.85, wet) * (1 - small)
	if dew > 0:
		drop_rng = canvas.rng(15)
		yy_, xx_ = moss._scatter((d < -0.016) & seen, px * 0.115, drop_rng)
		for y, x in zip(yy_, xx_):
			if drop_rng.random() > 0.6 * dew:
				continue
			r = px * drop_rng.uniform(0.011, 0.019)
			where, yy, xx = moss._window(picture.shape, y, x, r * 1.9)
			drop = np.hypot((xx + side_light[0] * r * 0.35) / r, (yy - r * 0.42) / r)
			picture[where][..., :3] *= 1 - 0.55 * smoothstep(1.45, 0.75, drop)[..., None]
			u, v = xx / r, yy / r
			q = u * u + v * v
			cover = np.clip((1 - np.sqrt(q)) * r + 0.5, 0, 1)
			under = picture[where][..., :3]
			inside = cover > 0.5
			gathered = under[inside].mean(0) if inside.any() else np.zeros(3, np.float32)
			lean_ = -(u * side_light[0] * 0.5 - v * 0.9)
			caustic = smoothstep(0.1, 0.9, lean_) * np.exp(-((q - 0.45) / 0.28) ** 2)
			edge_dark = smoothstep(0.5, 1.0, q) * np.clip(0.55 + 0.65 * v, 0.2, 1)
			water = (gathered * 0.65 + under * 0.35) * 1.15 + daylight * moss._linear('#9fcf70') * 0.05
			lens = water * (1 - 0.85 * edge_dark)[..., None] + daylight * moss._linear('#c8f29a') * (0.3 * caustic)[..., None]
			lens = lens + sky * (0.14 * smoothstep(0.45, 0.9, q) * np.clip(-v, 0, 1) * (0.4 + 0.6 * light.level))[..., None]
			glint = np.exp(-(((u - side_light[0] * 0.4) ** 2 + (v - side_light[1] * 0.4) ** 2) / 0.06))
			lens = lens + daylight * (glint * 1.5)[..., None]
			moss._paint(picture, where, lens, cover)

	# --- spore stalks ---
	wanted = int(round(spores * 12))
	fade = smoothstep(30, 90, canvas.px)
	if wanted and fade > 0:
		spore_rng = canvas.rng(16)
		up = outward_field[..., 1] < -0.75
		yy_, xx_ = moss._scatter((d > -0.035) & (d < -0.016) & up, px * 0.02, spore_rng)
		sky_above = np.array([(d[:max(int(y - 0.06 * px), 1), int(x)] > 0).all() for y, x in zip(yy_, xx_)], bool)
		yy_, xx_ = yy_[sky_above], xx_[sky_above]
		for i in moss._spread_out(yy_, xx_, np.zeros(len(yy_)), wanted, px * 0.10, spore_rng):
			start = np.array((xx_[i], yy_[i]))
			long = px * spore_rng.uniform(0.085, 0.165)
			lean_ = spore_rng.uniform(-0.45, 0.45)
			bend = spore_rng.uniform(-0.4, 0.4)
			points = [start]
			for j in range(1, 9):
				a = lean_ + bend * (j / 8) ** 2 * 1.6
				points.append(points[-1] + np.array((np.sin(a), -np.cos(a))) * long / 8)
			thick = max(px * 0.0030, 0.6)
			red = moss._linear('#96342a') * daylight * 0.8
			moss._line(picture, points, np.linspace(thick * 1.25, thick * 0.85, 9), red, daylight * 0.14, side_light)
			a = lean_ + bend * 1.6 + spore_rng.uniform(0.2, 0.9) * (1 if bend > 0 else -1)
			along = np.array((np.sin(a), -np.cos(a)))
			ry, rx = px * spore_rng.uniform(0.014, 0.019), px * 0.0068
			centre = points[-1] + along * ry * 0.85
			where, yy, xx = moss._window(picture.shape, centre[1], centre[0], ry * 2)
			u = (xx * -along[1] + yy * along[0]) / rx
			v = (xx * along[0] + yy * along[1]) / ry
			q = np.sqrt(u * u + v * v)
			nz = np.sqrt(np.clip(1 - q * q, 0, 1))
			nx, ny = -u * along[1] + v * along[0], u * along[0] + v * along[1]
			facing = np.clip((nx * toward[0] + ny * toward[1] + nz * toward[2] + 0.3) / 1.3, 0, 1)
			brown = moss._linear('#a95a28') * wet + moss._linear('#9a6a3a') * (1 - wet)
			shell = brown * (key * (facing * strength * 0.8)[..., None] + sky * 0.45)
			moss._paint(picture, where, shell, np.clip((1 - q) * rx + 0.5, 0, 1) * fade)
			moss._line(picture, [centre + along * ry * 0.85, centre + along * ry * 1.55], [thick * 1.1, thick * 0.4], red * 0.8, daylight * 0.1, side_light)

	# --- mushrooms ---
	if glow > 0:
		picture = moss._mushrooms(canvas, picture, d, outward_field[..., 1], px, seen, glow, daylight, night)

	# --- average down, shadow on the card, roll off, sRGB -----------------------------------------------------------------
	out = picture.reshape(canvas.shape[0], k, canvas.shape[1], k, 4).mean((1, 3))
	px = canvas.px
	cover = out[..., 3]
	cast = moss._blur(nd.shift(cover, (0.028 * px, -side_light[0] * 0.012 * px), order=1), 0.022 * px) * 0.5
	touch = nd.gaussian_filter(nd.shift(cover, (0.008 * px, 0), order=1), 0.007 * px) * 0.3
	shadow = np.zeros_like(out)
	shadow[..., 3] = 1 - (1 - cast) * (1 - touch)
	out = over(out, shadow)
	a = out[..., 3:]
	rgb = out[..., :3] / np.maximum(a, 1e-5)
	rgb = np.where(rgb > 0.6, 0.6 + 0.4 * np.tanh((rgb - 0.6) / 0.4), rgb)
	return np.concatenate((moss._srgb(rgb) * a, a), -1).astype(np.float32)


def render_gpu(canvas, wet=0.7, fuzz=0.5, spores=0.6, glow=0.0) -> np.ndarray:
	"""`moss.render` on the GPU (same result, premultiplied RGBA float H x W x 4); needs an adapter."""
	engine = gpu.engine()
	if engine is None:
		raise RuntimeError('no wgpu adapter')
	with engine.lock:
		return _render(engine, canvas, wet, fuzz, spores, glow)
