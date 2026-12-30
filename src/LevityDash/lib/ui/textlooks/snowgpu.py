"""`snow` on the GPU: the lighting, shadows, diffusion blurs, crystals and colour in WGSL; the snow's shape stays CPU.

See `gpu.py` for the substrate. What stays on the CPU for snow, and why: the outline, the drifted cover and the joined
height field (`snow._drift`, `snow._packed`, `snow._scoops`, `snow._crumbs`) are shape work — distance transforms,
labelling, `map_coordinates`, and the soft spline noise fields (`canvas.noise`), all seeded lists and fields whose
scipy cubic interpolation is the reference. They are uploaded as float textures; the per-pixel shading chain runs in
WGSL: the marched sun shadow (18 taps), the three diffusion blurs, normals, grain, creases, the thin-edge glow, the
snow's crystals and the sRGB ink, then the ground shadow is laid under it (CPU, `snow._ground`).

`render_gpu(canvas, **settings)` has the same result and contract as `snow.render` (premultiplied RGBA float, H x W x 4).
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as nd

from . import gpu, noise as cubic_noise, over, smoothstep, snow

__all__ = ['render_gpu']


_CAST = """
struct U { a: vec4<f32>, b: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tH: texture_2d<f32>;
fn getC(t: texture_2d<f32>, size: vec2<i32>, p: vec2<i32>) -> f32 {
    if (p.x < 0 || p.y < 0 || p.x >= size.x || p.y >= size.y) { return 0.0; }
    return textureLoad(t, p, 0).r;
}
fn bilC(t: texture_2d<f32>, size: vec2<i32>, c: vec2<f32>) -> f32 {
    let lo = vec2<i32>(floor(c));
    let f = c - vec2<f32>(lo);
    let hi = lo + vec2<i32>(1);
    let a = getC(t, size, lo);
    let b = getC(t, size, vec2<i32>(hi.x, lo.y));
    let c2 = getC(t, size, vec2<i32>(lo.x, hi.y));
    let d = getC(t, size, hi);
    return mix(mix(a, b, f.x), mix(c2, d, f.x), f.y);
}
fn sstep(lo: f32, hi: f32, x: f32) -> f32 {
    let t = clamp((x - lo) / (hi - lo), 0.0, 1.0);
    return t * t * (3.0 - 2.0 * t);
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let size = vec2<i32>(i32(u.a.x), i32(u.a.y));
    let dx = u.a.z;
    let dy = u.a.w;
    let rise = u.b.x;
    let far = u.b.y;
    let at = vec2<f32>(f32(p.x), f32(p.y));
    let here = textureLoad(tH, p, 0).r;
    var worst = 0.0;
    for (var k = 0; k < 18; k++) {
        let s = exp(log(far) * f32(k) / 17.0);
        let there = bilC(tH, size, at + vec2<f32>(dx, dy) * s);
        worst = max(worst, (there - here - rise * s) / (0.8 + 0.16 * s));
    }
    return vec4<f32>(1.0 - sstep(0.0, 1.0, worst), 0.0, 0.0, 0.0);
}
"""

_ZOOM = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tHalf: texture_2d<f32>;
fn bil(t: texture_2d<f32>, size: vec2<i32>, c: vec2<f32>) -> f32 {
    let cc = clamp(c, vec2<f32>(0.0), vec2<f32>(size) - 1.0);
    let lo = vec2<i32>(floor(cc));
    let hi = min(lo + vec2<i32>(1), size - vec2<i32>(1));
    let f = cc - vec2<f32>(lo);
    let a = textureLoad(t, lo, 0).r;
    let b = textureLoad(t, vec2<i32>(hi.x, lo.y), 0).r;
    let c2 = textureLoad(t, vec2<i32>(lo.x, hi.y), 0).r;
    let d = textureLoad(t, hi, 0).r;
    return mix(mix(a, b, f.x), mix(c2, d, f.x), f.y);
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let dims = vec2<f32>(textureDimensions(tHalf));
    let q = (vec2<f32>(p) + 0.5) * dims / u.a.xy - 0.5;
    return vec4<f32>(bil(tHalf, vec2<i32>(dims), q), 0.0, 0.0, 0.0);
}
"""

_SUN = """
struct U { a: vec4<f32>, b: vec4<f32>, c: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tH: texture_2d<f32>;
@group(0) @binding(2) var tGrain: texture_2d<f32>;
@group(0) @binding(3) var tFall: texture_2d<f32>;
@group(0) @binding(4) var tCast: texture_2d<f32>;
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
fn sstep(lo: f32, hi: f32, x: f32) -> f32 {
    let t = clamp((x - lo) / (hi - lo), 0.0, 1.0);
    return t * t * (3.0 - 2.0 * t);
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let size = vec2<i32>(i32(u.a.x), i32(u.a.y));
    let span = u.a.w;
    let toward = u.b.xyz;
    let fine = u.b.w;
    let grain = u.c.x;
    let g = grad(tH, p, size);
    let n = normalize(vec3<f32>(-g.x, -g.y, 1.0));
    var facing = dot(n, toward);
    let noise = textureLoad(tGrain, p, 0).r;
    let skim = exp(-((facing - 0.14) / 0.27) * ((facing - 0.14) / 0.27));
    facing = facing + noise * 0.13 * grain * fine * skim;
    var sun = sstep(-0.28, span, facing);
    sun = sun * (0.35 + 0.65 * textureLoad(tCast, p, 0).r);
    let fall = clamp(textureLoad(tFall, p, 0).r, -1.0, 1.0);
    sun = sun * (0.95 + 0.05 * fall);
    return vec4<f32>(sun, 0.0, 0.0, 0.0);
}
"""

_PACK = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tSun: texture_2d<f32>;
@group(0) @binding(2) var tAlpha: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let s = textureLoad(tSun, p, 0).r;
    let a = textureLoad(tAlpha, p, 0).r;
    return vec4<f32>(s * a * u.a.x, a, 0.0, 0.0);
}
"""

_SUN3 = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tSun: texture_2d<f32>;
@group(0) @binding(2) var tB1: texture_2d<f32>;
@group(0) @binding(3) var tB2: texture_2d<f32>;
@group(0) @binding(4) var tB3: texture_2d<f32>;
fn channel(b: texture_2d<f32>, p: vec2<i32>) -> f32 {
    let v = textureLoad(b, p, 0);
    return v.r / (v.g + 1e-5);
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let sun = textureLoad(tSun, p, 0).r;
    let c = 0.45 + 0.55 * u.a.x;
    let r = 1.0 - (1.0 - (0.55 * sun + 0.45 * channel(tB1, p))) * c;
    let g = 1.0 - (1.0 - (0.55 * sun + 0.45 * channel(tB2, p))) * c;
    let b = 1.0 - (1.0 - (0.55 * sun + 0.45 * channel(tB3, p))) * c;
    return vec4<f32>(r, g, b, 0.0);
}
"""

_SHADE = """
struct U { a: vec4<f32>, b: vec4<f32>, c: vec4<f32>, d: vec4<f32>, e: vec4<f32>, f: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tH: texture_2d<f32>;
@group(0) @binding(2) var tAlpha: texture_2d<f32>;
@group(0) @binding(3) var tSun3: texture_2d<f32>;
@group(0) @binding(4) var tBlurH: texture_2d<f32>;
@group(0) @binding(5) var tBlurInside: texture_2d<f32>;
@group(0) @binding(6) var tBlurCover: texture_2d<f32>;
@group(0) @binding(7) var tInner: texture_2d<f32>;
@group(0) @binding(8) var<storage, read> spots: array<vec4<f32>>;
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
fn srgb1(v: f32) -> f32 {
    let c = clamp(v, 0.0, 1.0);
    return select(c * 12.92, 1.055 * pow(c, 1.0 / 2.4) - 0.055, c > 0.0031308);
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let W = i32(u.a.x);
    let H = i32(u.a.y);
    let size = vec2<i32>(W, H);
    let px = u.a.z;
    let fine = u.a.w;
    let toward = u.b.xyz;
    let overcast = u.b.w;
    let lit = u.c.rgb;
    let night = u.c.w;
    let shade = u.d.rgb;
    let level = u.d.w;
    let ink = u.e.rgb;
    let reach = u.e.w;
    let count = i32(u.f.x);
    let at = vec2<f32>(f32(p.x), f32(p.y));
    let height = textureLoad(tH, p, 0).r;
    let alpha = textureLoad(tAlpha, p, 0).r;
    let sun = textureLoad(tSun3, p, 0).rgb;
    let gh = grad(tH, p, size);
    let n = normalize(vec3<f32>(-gh.x, -gh.y, 1.0));
    var linear = shade + (lit - shade) * sun * (1.0 - 0.25 * overcast);
    linear += overcast * 0.3 * (lit - linear) * clamp(-n.y + 0.3, 0.0, 1.0);
    let crease = clamp((textureLoad(tBlurH, p, 0).r - height) / (0.028 * px), 0.0, 1.0) * textureLoad(tInner, p, 0).r;
    linear *= 1.0 - (crease * 0.4) * vec3<f32>(1.0, 0.8, 0.45);
    let under = clamp(n.y, 0.0, 1.0);
    linear += (under * 0.04 * (0.25 + 0.75 * level)) * vec3<f32>(0.6, 0.75, 1.0);
    let gc = grad(tBlurCover, p, size);
    let glen = sqrt(gc.x * gc.x + gc.y * gc.y) + 1e-6;
    let flat = sqrt(toward.x * toward.x + toward.y * toward.y) + 1e-6;
    let away = clamp((gc.x * toward.x + gc.y * toward.y) / (glen * flat), 0.0, 1.0);
    let thin = exp(-textureLoad(tBlurInside, p, 0).r / max(0.016 * px, 1.0));
    let glow = away * thin * 0.5 * fine * (1.0 - 0.6 * overcast);
    linear += (shade + (lit - shade) * 0.8 - linear) * glow;
    linear = clamp(linear, vec3<f32>(0.0), vec3<f32>(1.0)) * ink;
    var colour = vec3<f32>(srgb1(linear.r), srgb1(linear.g), srgb1(linear.b));
    for (var i = 0; i < count; i++) {
        let sp = spots[i];
        let dx = at.x - sp.x;
        let dy = at.y - sp.y;
        if (abs(dx) > reach || abs(dy) > reach) { continue; }
        let q = dx * dx + dy * dy;
        let w2 = sp.z * sp.z;
        let bright = sp.w;
        let low = 1.0 - 0.05 * bright * exp(-q / (2.0 * (sp.z * 2.6) * (sp.z * 2.6)));
        colour = colour * low + (vec3<f32>(1.0) - colour * low) * (exp(-q / (2.0 * w2)) * (0.45 + 0.55 * bright));
    }
    return vec4<f32>(colour * alpha, alpha);
}
"""

for _name, _source in [('snowcast', _CAST), ('snowzoom', _ZOOM), ('snowsun', _SUN), ('snowpack', _PACK),
                       ('snowsun3', _SUN3), ('snowshade', _SHADE)]:
	gpu._PROGRAMS[_name] = _source


def _spots(canvas, sun1, cover, amount, px):
	"""The crystals `snow._sparkle` picks (same rng draws), as (x, y, width, bright) for the shader."""
	rng = canvas.rng(7)
	spots = np.argwhere((snow._inside_distance(cover) > 0.018 * px) & (sun1 > 0.15) & (sun1 < 0.8))
	out = []
	if not len(spots):
		return out
	count = int(round(amount * len(spots) / (px * px) * 150)) + 1
	reach = max(int(0.014 * px), 2)
	h, w = canvas.shape
	for y, x in spots[rng.choice(len(spots), min(count, len(spots)), replace=False)]:
		if not (reach <= y < h - reach and reach <= x < w - reach):
			continue
		bright = rng.uniform(0, 1) ** 2
		width = max(px * (0.0014 + 0.002 * bright), 0.6)
		out.append((float(x), float(y), width, bright))
	return out


def _render(engine, canvas, cap, grain, sparkle, soft, blue, crumbs):
	px, light = float(canvas.px), canvas.light
	mask = canvas.mask.astype(np.float32)
	h, w = canvas.shape
	fine = float(smoothstep(45, 140, px))

	# --- the snow's shape: CPU, as in `snow.render` ---------------------------------------------------------------
	stroke = max(canvas.stroke * px, 1.5)
	fatten = max(0.062 * px - stroke, 0.0) * 0.6
	if fatten > 0.3:
		away = nd.distance_transform_edt(mask <= 0.5) - 0.5
		mask = np.maximum(mask, np.clip(fatten - away + 0.5, 0, 1)).astype(np.float32)
		mask = smoothstep(0.2, 0.8, snow._blur(mask, 0.8)).astype(np.float32)
		stroke += fatten
	most = cap * min(0.16, 1.45 * stroke / px) * px
	cover, load = snow._drift(mask, px, most, canvas.noise(0.13, 1), canvas.noise(0.22, 8))
	height = snow._packed(cover, load, stroke, soft, px)
	rough = (canvas.noise(0.08, 2) * 0.0016 + canvas.noise(0.016, 12) * 0.0019 + canvas.noise(0.007, 15) * 0.0009) * px * fine
	yy, xx = np.indices(mask.shape, np.float32)
	if rough.any():
		cover = nd.map_coordinates(cover, [yy + rough, xx + np.roll(rough, int(0.21 * px), 1)], order=1, mode='constant')
	inner = smoothstep(0, stroke * 0.8, snow._inside_distance(cover))
	height += (canvas.noise(0.24, 3) * 0.011 + canvas.noise(0.1, 4) * 0.0024 * fine) * px * inner
	height += snow._scoops(canvas, cover, stroke) * inner * (0.4 + 0.6 * fine)
	crumb_height, crumb_alpha = snow._crumbs(canvas, cover, crumbs)
	height = height + crumb_height
	alpha = np.maximum(np.clip(cover, 0, 1), crumb_alpha)

	toward = np.array(light.toward, np.float32) * np.array([1.25, 1.0, 0.62], np.float32)
	toward[2] = max(toward[2], 0.3)
	toward /= np.linalg.norm(toward)
	span = float(toward[2]) + 0.42
	flat = float(np.hypot(toward[0], toward[1]))

	# light colours, exactly as `snow.render` builds them
	warmth = float(smoothstep(0.2, 0.65, 1 - light.key[2] / max(light.key[0], 1e-3)))
	overcast, level = light.overcast, light.level
	night = float(1 - smoothstep(0.0, 0.7, level))
	key = np.array(light.key, np.float32)
	lit = (key / key.max()) ** 0.4 * 0.97
	ambient = np.array(light.ambient, np.float32)
	ambient = ambient / ambient.max()
	shade = ambient * (np.array([0.52, 0.605, 0.72], np.float32) * (1 - warmth) + np.array([0.41, 0.385, 0.53], np.float32) * warmth)
	grey = np.full(3, float(shade @ np.array([0.21, 0.72, 0.07], np.float32)), np.float32)
	shade = np.clip(grey + (shade - grey) * (blue / 0.6), 0, 1)
	lit = lit + (np.array([0.86, 0.89, 0.94], np.float32) - lit) * overcast
	shade = shade + (np.array([0.39, 0.47, 0.62], np.float32) - shade) * overcast * 0.75
	lit = lit * (1 - night * np.array([0.34, 0.27, 0.14], np.float32))
	shade = shade * (1 - night * np.array([0.68, 0.62, 0.48], np.float32))
	ink = snow._linear(canvas.ink)

	grain_field = (cubic_noise(mask.shape, max(0.0027 * px, 0.8), canvas.rng(5), 2, 0.7) if (grain > 0 and fine > 0)
	               else np.zeros(mask.shape, np.float32)).astype(np.float32)
	fall_field = canvas.noise(0.45, 14).astype(np.float32)
	inside = snow._inside_distance(cover)

	# --- GPU: shadow march, diffusion blurs, shading -------------------------------------------------------------
	txH = engine.upload('snow~h', height)
	txAlpha = engine.upload('snow~alpha', alpha)
	txCover = engine.upload('snow~cover', cover)
	txInner = engine.upload('snow~inner', inner)
	txInside = engine.upload('snow~inside', inside)
	txGrain = engine.upload('snow~grain', grain_field)
	txFall = engine.upload('snow~fall', fall_field)

	enc = engine.begin()
	if flat < 1e-3:
		cast = engine.upload('snow~cast', np.ones(mask.shape, np.float32))
	else:
		half = 2 if px > 140 else 1
		small = (height[::half, ::half] / half).astype(np.float32)
		sh, sw = small.shape
		txSmall = engine.upload('snow~small', small)
		dx, dy, rise = float(toward[0] / flat), float(toward[1] / flat), float(max(toward[2], 0.25) / flat)
		far = max(0.2 * px / half, 2.0)
		castTiny = engine.target('snow~casttiny', sw, sh)
		engine.draw(enc, 'snowcast', castTiny, textures=(txSmall,), uniform=gpu._u(sw, sh, dx, dy, rise, far))
		litSmall = engine.blur(enc, castTiny, 'snow~castblur', 0.008 * px / half)
		if half > 1:
			cast = engine.target('snow~castfull', w, h)
			engine.draw(enc, 'snowzoom', cast, textures=(litSmall,), uniform=gpu._u(w, h))
		else:
			cast = litSmall

	sunT = engine.target('snow~sun', w, h)
	engine.draw(enc, 'snowsun', sunT, textures=(txH, txGrain, txFall, cast),
	            uniform=gpu._u(w, h, px, span, *toward, fine, grain))
	packed = engine.target('snow~packed', w, h)
	engine.draw(enc, 'snowpack', packed, textures=(sunT, txAlpha), uniform=gpu._u(1.0))
	b1 = engine.blur(enc, packed, 'snow~b1', max(0.022 * px, 0.4), constant=True)
	b2 = engine.blur(enc, packed, 'snow~b2', max(0.016 * px, 0.4), constant=True)
	b3 = engine.blur(enc, packed, 'snow~b3', max(0.01 * px, 0.4), constant=True)
	sun3 = engine.target('snow~sun3', w, h)
	engine.draw(enc, 'snowsun3', sun3, textures=(sunT, b1, b2, b3), uniform=gpu._u(fine))
	blurH = engine.blur(enc, txH, 'snow~blurh', 0.035 * px, constant=True)
	blurInside = engine.blur(enc, txInside, 'snow~blurinside', max(0.01 * px, 0.6), constant=True)
	blurCover = engine.blur(enc, txCover, 'snow~blurcover', max(0.03 * px, 1.0), constant=True)
	sun_cpu = engine.read_rgba(enc, sun3)[..., :3]

	# --- crystals: picked on the CPU with the look's rng, applied per pixel on the GPU ---------------------------
	spots = []
	if sparkle > 0 and fine > 0:
		spots = _spots(canvas, sun_cpu[..., 1], cover, sparkle * fine * (1 - 0.75 * overcast), px)
	spot_array = np.array(spots, np.float32).reshape(-1, 4) if spots else np.zeros((1, 4), np.float32)

	enc = engine.begin()
	out = engine.target('snow~out', w, h)
	engine.draw(enc, 'snowshade', out,
	            textures=(txH, txAlpha, sun3, blurH, blurInside, blurCover, txInner),
	            uniform=gpu._u(w, h, px, fine, *toward, overcast, *lit, night, *shade, level, *ink,
	                           max(int(0.014 * px), 2), len(spots), 0, 0),
	            storage=(engine.storage(spot_array),))
	snowed = engine.read_rgba(enc, out)
	return over(snowed, snow._ground(canvas, cover, crumb_alpha, toward, level))


def render_gpu(canvas, cap=0.5, grain=0.5, sparkle=0.5, soft=0.6, blue=0.6, crumbs=0.25) -> np.ndarray:
	"""`snow.render` on the GPU (same result, premultiplied RGBA float H x W x 4); needs an adapter."""
	engine = gpu.engine()
	if engine is None:
		raise RuntimeError('no wgpu adapter')
	with engine.lock:
		return _render(engine, canvas, cap, grain, sparkle, soft, blue, crumbs)
