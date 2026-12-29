"""`cloud` on the GPU: the volume in WGSL, the shading and finishing in WGSL; the shape and light sweep stay on the CPU.

See `gpu.py` for the substrate and what stays CPU-side. `render_gpu(canvas, **settings)` has the same result and
contract as `cloud.render` (premultiplied RGBA float, H x W x 4).
"""
from __future__ import annotations

import numpy as np
from concurrent.futures import ThreadPoolExecutor
from scipy import ndimage as nd

from . import cloud, gpu
from . import noise as smooth_noise
from . import smoothstep

__all__ = ['render_gpu']


def _prepare(engine, canvas, puff, detail, wisps, softness, shade, storm):
	px, light = float(canvas.px), canvas.light
	height, width = canvas.shape
	big_text = float(smoothstep(22, 120, px))
	grand = float(smoothstep(60, 220, px))
	rng = canvas.rng(7)
	f = max(round(px / 140), 1)
	small = ((height + f - 1) // f, (width + f - 1) // f)
	sh, sw = small
	signed = (canvas.distance * px).astype(np.float32)
	stroke_share = float(np.clip(canvas.stroke, 0.035, 0.13))
	stroke = stroke_share * px
	depth = np.maximum(-signed, 0)
	local = nd.maximum_filter(depth, max(int(stroke * 2.2), 3))
	local = np.minimum(nd.gaussian_filter(local, stroke * 0.4), stroke * 1.25)
	u = px / f
	halfway = ((height + 1) // 2, (width + 1) // 2)

	# the noise fields and the allowed reach are independent of the billows: make them beside the ball loop
	def field(size, salt, octaves, gain=0.6, stretch=(1.0, 1.0)):
		return smooth_noise(halfway, max(size * px / 2, 1.0), canvas.rng(salt), octaves, gain, stretch).astype(np.float32)

	specs = {'n14': (0.03, 14, 3), 'n15': (0.03, 15, 3), 'n18': (0.014, 18, 2), 'n19': (0.014, 19, 2),
	         'grit': (0.016, 26, 3), 'n23': (0.25, 23, 1), 'n27': (0.07, 27, 2), 'n28': (0.07, 28, 2), 'n29': (0.19, 29, 1)}
	pool = ThreadPoolExecutor(max_workers=6)
	allowedFuture = pool.submit(cloud._allowed, signed, px)
	noiseFutures = {name: pool.submit(field, *spec) for name, spec in specs.items()}
	noiseFutures['fibres'] = pool.submit(field, 0.022, 25, 3, 0.65, (3.2, 1.0))
	balls = cloud._balls(signed, px, stroke, local, puff, rng)

	def shrink(a):
		return nd.zoom(a, (sh / height, sw / width), order=1, mode='nearest', grid_mode=True, prefilter=False)

	def grow(a):
		return nd.zoom(a, (height / sh, width / sw), order=1, mode='nearest', grid_mode=True, prefilter=False)

	s_signed = (shrink(signed) / f).astype(np.float32)
	s_local = (shrink(local) / f).astype(np.float32)
	reach = max([(abs(z) + r) for _, _, z, r in balls], default=stroke) / f
	half = int(reach + 0.035 * u) + 3
	nz = 2 * half + 1
	k = max(stroke_share * u * 0.3, 0.8)

	# the rim's looseness: gradient of the smoothed coarse outline, broken by patches of noise
	smooth_signed = nd.gaussian_filter(s_signed, max(stroke / f * 0.6, 1.0))
	gy, gx = np.gradient(smooth_signed)
	length = np.sqrt(gx * gx + gy * gy) + 0.25
	gx, gy = gx / length, gy / length
	loose = smoothstep(-0.2, 0.95, 0.75 * gx + 0.65 * gy).astype(np.float32)
	patches = smooth_noise(small, max(0.16 * u, 1.0), canvas.rng(21))
	loose = np.clip(loose * (0.8 + 0.35 * patches) + 0.12 * patches, 0, 1).astype(np.float32)
	lit_side = (1 - grow(smoothstep(0.1, 0.8, loose))).astype(np.float32)
	allowed = allowedFuture.result()
	noises = {name: future.result() for name, future in noiseFutures.items()}
	pool.shutdown(wait=True)

	# the three turbulence grids (random values; the interpolation is the shader's)
	volshape = (nz, sh, sw)
	cells = (max(0.062 * u, 1.5), max(0.03 * u, 1.3), max(0.014 * u, 1.2))
	grids, dims = [], []
	for salt, cell in zip((31, 32, 33), cells):
		dims.append(tuple(int(n / cell) + 4 for n in volshape))
		grids.append((canvas.rng(salt).random(dims[-1]).astype(np.float32) * 2 - 1).ravel())
	offsets = [0]
	for g in grids:
		offsets.append(offsets[-1] + g.size)
	noise_buffer = np.concatenate(grids).astype(np.float32)
	ball_array = np.array([((x + 0.5) / f - 0.5, (y + 0.5) / f - 0.5, z / f, r / f) for x, y, z, r in balls],
	                      np.float32).reshape(-1, 4) if balls else np.zeros((1, 4), np.float32)

	rows = np.nonzero(canvas.mask.max(axis=1) > 0.5)[0]
	top, bottom = (int(rows[0]), int(rows[-1])) if len(rows) else (0, height - 1)

	return dict(canvas=canvas, px=px, light=light, height=height, width=width, big_text=big_text, grand=grand, f=f,
	            sh=sh, sw=sw, u=u, stroke=stroke, stroke_share=stroke_share, k=k, half=half, nz=nz, balls=ball_array,
	            s_signed=s_signed, s_local=s_local, loose=loose, lit_side=lit_side, allowed=allowed, signed=signed,
	            cells=cells, dims=dims, offsets=offsets, noise=noise_buffer, ball_count=len(balls),
	            noises=noises, halfway=halfway, top=top, bottom=bottom, puff=puff, detail=detail, wisps=wisps,
	            softness=softness, shade=shade, storm=storm)


def _volume(engine, p):
	"""Draw the density volume into an r32float atlas and read it back as (nz, sh, sw)."""
	sw, sh, nz = p['sw'], p['sh'], p['nz']
	tiles, atlas_h, atlas_w = gpu._atlas_shape(sw, sh, nz)
	target = engine.target('cloud~rho', atlas_w, atlas_h, 'r32float')
	uniform = gpu._u(
		sw, sh, nz, p['half'],
		p['u'], p['k'], p['big_text'], p['puff'],
		p['grand'], p['detail'], p['softness'], tiles,
		*p['cells'], p['ball_count'],
		p['dims'][0][2], p['dims'][0][1], p['dims'][0][0], p['offsets'][0],
		p['dims'][1][2], p['dims'][1][1], p['dims'][1][0], p['offsets'][1],
		p['dims'][2][2], p['dims'][2][1], p['dims'][2][0], p['offsets'][2],
	)
	encoder = engine.begin()
	engine.draw(encoder, 'field', target,
	            textures=(engine.upload('cloud~s_signed', p['s_signed']), engine.upload('cloud~s_local', p['s_local']),
	                      engine.upload('cloud~loose', p['loose'])),
	            uniform=uniform, storage=(engine.storage(p['noise']), engine.storage(p['balls'])))
	atlas = engine.read_r(encoder, target)
	u = atlas.reshape((atlas_h // sh, sh, atlas_w // sw, sw)).transpose(0, 2, 1, 3)
	out = np.zeros((nz, sh, sw), np.float32)
	for z in range(nz):
		t = z // tiles
		tx = z % tiles
		out[z] = u[t, tx]
	return out


gpu._PROGRAMS['field'] = gpu._FIELD

_BIL = """
fn sstep(lo: f32, hi: f32, x: f32) -> f32 {
    let t = clamp((x - lo) / (hi - lo), 0.0, 1.0);
    return t * t * (3.0 - 2.0 * t);
}
fn bil(t: texture_2d<f32>, size: vec2<i32>, c: vec2<f32>) -> vec4<f32> {
    let cc = clamp(c, vec2<f32>(0.0), vec2<f32>(size) - 1.0);
    let lo = vec2<i32>(floor(cc));
    let hi = min(lo + vec2<i32>(1), size - vec2<i32>(1));
    let f = cc - vec2<f32>(lo);
    let a = textureLoad(t, lo, 0);
    let b = textureLoad(t, vec2<i32>(hi.x, lo.y), 0);
    let c2 = textureLoad(t, vec2<i32>(lo.x, hi.y), 0);
    let d = textureLoad(t, hi, 0);
    return mix(mix(a, b, f.x), mix(c2, d, f.x), f.y);
}
fn zoomHalf(t: texture_2d<f32>, at: vec2<f32>, full: vec2<f32>) -> f32 {
    let dims = vec2<f32>(textureDimensions(t));
    return bil(t, vec2<i32>(dims), (at + 0.5) * dims / full - 0.5).r;
}
fn shiftAt(t: texture_2d<f32>, size: vec2<i32>, at: vec2<f32>) -> f32 {
    if (at.x < 0.0 || at.y < 0.0 || at.x > f32(size.x - 1) || at.y > f32(size.y - 1)) { return 0.0; }
    let lo = vec2<i32>(floor(at));
    let hi = min(lo + vec2<i32>(1), size - vec2<i32>(1));
    let f = at - vec2<f32>(lo);
    let a = textureLoad(t, lo, 0).r;
    let b = textureLoad(t, vec2<i32>(hi.x, lo.y), 0).r;
    let c = textureLoad(t, vec2<i32>(lo.x, hi.y), 0).r;
    let d = textureLoad(t, hi, 0).r;
    return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}
"""

# Packing passes at the coarse size: (r, g, ...) of what the blurs and the full-size pass need.
_PACK_FA = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tAlpha: texture_2d<f32>;
@group(0) @binding(2) var tFront: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let a = textureLoad(tAlpha, p, 0).r;
    let f = textureLoad(tFront, p, 0).r;
    return vec4<f32>(f * a * u.a.x, a, 0.0, 0.0);
}
"""

_BROAD = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tSigned: texture_2d<f32>;
@group(0) @binding(2) var tLocal: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let ss = textureLoad(tSigned, p, 0).r;
    let sl = textureLoad(tLocal, p, 0).r * u.a.x;
    return vec4<f32>(sqrt(max(-ss * (2.0 * sl + 2.0 + ss), 0.0)), 0.0, 0.0, 0.0);
}
"""

_GEO = """
struct U { size: vec4<f32>, light: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tFa1: texture_2d<f32>;
@group(0) @binding(2) var tFa2: texture_2d<f32>;
@group(0) @binding(3) var tBroad: texture_2d<f32>;
fn ratio(t: texture_2d<f32>, p: vec2<i32>, size: vec2<i32>) -> f32 {
    let c = clamp(p, vec2<i32>(0), size - vec2<i32>(1));
    let v = textureLoad(t, c, 0);
    return v.r / (v.g + 1e-4);
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let size = vec2<i32>(i32(u.size.x), i32(u.size.y));
    let lx = u.light.x;
    let ly = u.light.y;
    let lz = u.light.z;
    let surface = ratio(tFa1, p, size);
    var fy = 0.0;
    var fx = 0.0;
    if (p.y == 0) { fy = ratio(tFa1, p + vec2<i32>(0, 1), size) - surface; }
    else if (p.y == size.y - 1) { fy = surface - ratio(tFa1, p - vec2<i32>(0, 1), size); }
    else { fy = 0.5 * (ratio(tFa1, p + vec2<i32>(0, 1), size) - ratio(tFa1, p - vec2<i32>(0, 1), size)); }
    if (p.x == 0) { fx = ratio(tFa1, p + vec2<i32>(1, 0), size) - surface; }
    else if (p.x == size.x - 1) { fx = surface - ratio(tFa1, p - vec2<i32>(1, 0), size); }
    else { fx = 0.5 * (ratio(tFa1, p + vec2<i32>(1, 0), size) - ratio(tFa1, p - vec2<i32>(1, 0), size)); }
    fy *= 1.9;
    fx *= 1.9;
    let valley = clamp((ratio(tFa2, p, size) - surface) / (0.024 * u.size.z), 0.0, 1.0);
    let nLen = sqrt(fx * fx + fy * fy + 1.0);
    let facing = (-fx * lx - fy * ly + lz) / nLen;
    let broadAt = textureLoad(tBroad, clamp(p, vec2<i32>(0), size - vec2<i32>(1)), 0).r;
    var by = 0.0;
    var bx = 0.0;
    if (p.y == 0) { by = textureLoad(tBroad, p + vec2<i32>(0, 1), 0).r - broadAt; }
    else if (p.y == size.y - 1) { by = broadAt - textureLoad(tBroad, p - vec2<i32>(0, 1), 0).r; }
    else { by = 0.5 * (textureLoad(tBroad, p + vec2<i32>(0, 1), 0).r - textureLoad(tBroad, p - vec2<i32>(0, 1), 0).r); }
    if (p.x == 0) { bx = textureLoad(tBroad, p + vec2<i32>(1, 0), 0).r - broadAt; }
    else if (p.x == size.x - 1) { bx = broadAt - textureLoad(tBroad, p - vec2<i32>(1, 0), 0).r; }
    else { bx = 0.5 * (textureLoad(tBroad, p + vec2<i32>(1, 0), 0).r - textureLoad(tBroad, p - vec2<i32>(1, 0), 0).r); }
    let bLen = sqrt(bx * bx + by * by + 1.0);
    let whole = (-bx * lx - by * ly + lz) / bLen;
    let lambert = 0.72 * sstep(-0.35, 1.0, facing) + 0.28 * sstep(-0.5, 0.9, whole);
    return vec4<f32>(lambert, whole, valley, 0.0);
}
"""

_LIT0 = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tGeo: texture_2d<f32>;
@group(0) @binding(2) var tSun: texture_2d<f32>;
@group(0) @binding(3) var tAlpha: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let g = textureLoad(tGeo, p, 0);
    let sun = textureLoad(tSun, p, 0).r;
    let a = textureLoad(tAlpha, p, 0).r;
    let lit = (sstep(0.02, 0.95, sun) * (0.18 + 0.82 * g.r) + 0.1 * g.r) * (1.0 - 0.5 * g.b) * u.a.x;
    return vec4<f32>(lit * a, a, 0.0, 0.0);
}
"""

_PACK_LA = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tValue: texture_2d<f32>;
@group(0) @binding(2) var tAlpha: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let v = textureLoad(tValue, p, 0).r * u.a.x;
    let a = textureLoad(tAlpha, p, 0).r;
    return vec4<f32>(v * a, a, 0.0, 0.0);
}
"""

_PACK_COV = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tValue: texture_2d<f32>;
@group(0) @binding(2) var tAlpha: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let v = textureLoad(tValue, p, 0).r;
    let cov = clamp(textureLoad(tAlpha, p, 0).r * 1.6, 0.0, 1.0) * u.a.x;
    return vec4<f32>(v * cov, cov, 0.0, 0.0);
}
"""

_LIT1 = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tPacked: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let v = textureLoad(tPacked, p, 0);
    return vec4<f32>(v.r / (v.g + 1e-4) * u.a.x, 0.0, 0.0, 0.0);
}
"""

_LIT2 = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tLit: texture_2d<f32>;
@group(0) @binding(2) var tSpread: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let lit = textureLoad(tLit, p, 0).r;
    let sp = textureLoad(tSpread, p, 0);
    let spread = sp.r / (sp.g + 1e-4);
    let mixv = clamp((0.08 + 0.52 * (1.0 - spread)) * u.a.x, 0.0, 0.62);
    return vec4<f32>(lit * (1.0 - mixv) + spread * mixv, 0.0, 0.0, 0.0);
}
"""

_LIT3 = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tLit: texture_2d<f32>;
@group(0) @binding(2) var tPooled: texture_2d<f32>;
@group(0) @binding(3) var tGeo: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let lit = textureLoad(tLit, p, 0).r;
    let pl = textureLoad(tPooled, p, 0);
    let pooled = pl.r / (pl.g + 1e-4);
    let whole = textureLoad(tGeo, p, 0).g;
    let sunny = sstep(-0.55, 0.85, whole);
    let lowSun = u.a.x;
    let v = lit + (0.55 * pooled + 0.45 * (0.25 + 0.6 * sunny) - lit) * 0.6 * lowSun;
    return vec4<f32>(v, 0.0, 0.0, 0.0);
}
"""

_ZOOM_FULL = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tHalf: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let dims = vec2<f32>(textureDimensions(tHalf));
    let q = (vec2<f32>(p) + 0.5) * dims / u.a.xy - 0.5;
    return vec4<f32>(bil(tHalf, vec2<i32>(dims), q).r * u.a.z, 0.0, 0.0, 0.0);
}
"""

_P1 = """
struct U { a: vec4<f32>, b: vec4<f32>, c: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tAlpha: texture_2d<f32>;
@group(0) @binding(2) var tLoose: texture_2d<f32>;
@group(0) @binding(3) var tLitCov: texture_2d<f32>;
@group(0) @binding(4) var tOpen: texture_2d<f32>;
@group(0) @binding(5) var tN14: texture_2d<f32>;
@group(0) @binding(6) var tN15: texture_2d<f32>;
@group(0) @binding(7) var tN18: texture_2d<f32>;
@group(0) @binding(8) var tN19: texture_2d<f32>;
@group(0) @binding(9) var tGrit: texture_2d<f32>;
@group(0) @binding(10) var tSide: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let W = i32(u.a.x);
    let H = i32(u.a.y);
    let f = u.a.z;
    let px = u.a.w;
    let full = vec2<f32>(f32(W), f32(H));
    let at = vec2<f32>(f32(p.x), f32(p.y));
    let bigText = u.b.y;
    let grand = u.b.z;
    let detail = u.b.w;
    let tug = px * 0.0042 * bigText * (0.5 + detail);
    let litSide = textureLoad(tSide, p, 0).r;
    let crumb = px * 0.0036 * grand * detail * litSide;
    let y = at.y + zoomHalf(tN14, at, full) * tug + zoomHalf(tN18, at, full) * crumb;
    let x = at.x + zoomHalf(tN15, at, full) * tug + zoomHalf(tN19, at, full) * crumb;
    let smallSize = vec2<i32>(textureDimensions(tAlpha));
    let q = (vec2<f32>(x, y) + 0.5) / f - 0.5;
    let aRaw = bil(tAlpha, smallSize, q);
    let lc = bil(tLitCov, smallSize, q);
    let op = bil(tOpen, smallSize, q);
    let lo = bil(tLoose, smallSize, q);
    let alpha0 = clamp(aRaw.r, 0.0, 1.0);
    let lit = lc.r / (lc.g + 1e-4);
    let openness = op.r / (op.g + 1e-4);
    let leeward = sstep(0.1, 0.8, lo.r);
    let firm = sstep(0.08, 0.86, alpha0);
    var alpha = alpha0 + (firm - alpha0) * min(1.2 * (1.0 - u.c.x), 1.0) * (1.0 - leeward) * bigText;
    let grit = zoomHalf(tGrit, at, full) * grand * detail;
    let edge = 4.0 * alpha * (1.0 - alpha);
    alpha = clamp(alpha + grit * edge * (0.22 + 0.2 * (1.0 - leeward)), 0.0, 1.0);
    let litv = clamp(lit + grit * 0.035 * sstep(0.45, 0.9, lit) * (0.3 + edge), 0.0, 1.0);
    return vec4<f32>(alpha, litv, openness, leeward);
}
"""

_NEAR_PACK = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tState: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let size = vec2<i32>(textureDimensions(tState));
    let q = (vec2<f32>(p) + 0.5) * vec2<f32>(size) / u.a.xy - 0.5;
    let s = bil(tState, size, q);
    return vec4<f32>(s.g * s.r * u.a.z, s.r, 0.0, 0.0);
}
"""

_DRIFT = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tAlpha: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let size = vec2<i32>(i32(u.a.x), i32(u.a.y));
    let px = u.a.z;
    let wisps = u.a.w;
    let at = vec2<f32>(f32(p.x), f32(p.y));
    var best = textureLoad(tAlpha, p, 0).r;
    let shares = vec4<f32>(0.022, 0.046, 0.075, 0.0);
    let keeps = vec4<f32>(0.85, 0.65, 0.45, 0.0);
    for (var i = 0; i < 3; i++) {
        let step = shares[i] * px * (0.5 + wisps);
        let v = shiftAt(tAlpha, size, vec2<f32>(at.x - step, at.y - step * 0.12)) * keeps[i];
        best = max(best, v);
    }
    return vec4<f32>(best, 0.0, 0.0, 0.0);
}
"""

_P2 = """
struct U { a: vec4<f32>, b: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tState: texture_2d<f32>;
@group(0) @binding(2) var tDrift: texture_2d<f32>;
@group(0) @binding(3) var tNear: texture_2d<f32>;
@group(0) @binding(4) var tFibres: texture_2d<f32>;
@group(0) @binding(5) var tN27: texture_2d<f32>;
@group(0) @binding(6) var tN28: texture_2d<f32>;
@group(0) @binding(7) var tN29: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let W = i32(u.a.x);
    let H = i32(u.a.y);
    let px = u.a.z;
    let wisps = u.a.w;
    let full = vec2<f32>(f32(W), f32(H));
    let at = vec2<f32>(f32(p.x), f32(p.y));
    let s = textureLoad(tState, p, 0);
    let alpha0 = s.r;
    let lit = s.g;
    let openness = s.b;
    let drift = textureLoad(tDrift, p, 0).r;
    let n27 = zoomHalf(tN27, at, full);
    let n28 = zoomHalf(tN28, at, full);
    let n29 = zoomHalf(tN29, at, full);
    let fsize = vec2<i32>(textureDimensions(tFibres));
    let fib = bil(tFibres, fsize, vec2<f32>(at.x + n28 * px * 0.012, at.y + n27 * px * 0.018)).r;
    let wheres = sstep(0.0, 1.4, n29 + 0.35);
    let streak = sstep(-0.5, 1.6, fib) * wheres * drift * min(wisps * 2.0, 1.0);
    let nsize = vec2<i32>(textureDimensions(tNear));
    let nq = (at + 0.5) * vec2<f32>(nsize) / full - 0.5;
    let nr = bil(tNear, nsize, nq);
    let near = nr.r / (nr.g + 1e-5);
    let share = (streak * (1.0 - alpha0)) / (alpha0 + streak * (1.0 - alpha0) + 1e-5);
    let lit2 = lit * (1.0 - share) + clamp(near + 0.08, 0.0, 1.0) * share;
    let open2 = openness * (1.0 - share) + 0.7 * share;
    let alpha = alpha0 + streak * (1.0 - alpha0);
    return vec4<f32>(alpha, lit2, open2, 0.0);
}
"""

_FINISH = """
struct U { a: vec4<f32>, b: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tState: texture_2d<f32>;
@group(0) @binding(2) var tSigned: texture_2d<f32>;
@group(0) @binding(3) var tAllowed: texture_2d<f32>;
@group(0) @binding(4) var tMask: texture_2d<f32>;
@group(0) @binding(5) var tDist: texture_2d<f32>;
@group(0) @binding(6) var tN23: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let W = i32(u.a.x);
    let H = i32(u.a.y);
    let px = u.a.z;
    let strokeShare = u.a.w;
    let bigText = u.b.x;
    let shade = u.b.y;
    let top = u.b.z;
    let bottom = u.b.w;
    let full = vec2<f32>(f32(W), f32(H));
    let at = vec2<f32>(f32(p.x), f32(p.y));
    let s = textureLoad(tState, p, 0);
    var alpha = s.r;
    var lit = s.g;
    let openness = s.b;
    let diff = textureLoad(tSigned, p, 0).r - textureLoad(tAllowed, p, 0).r;
    let factor = select(sstep(1.0, -0.5, diff), sstep(px * 0.012, -px * 0.008, diff), px > 60.0);
    alpha = alpha * factor;
    lit = lit * bigText + (0.55 + 0.45 * lit) * (1.0 - bigText);
    if (bigText < 1.0) {
        alpha = max(alpha, textureLoad(tMask, p, 0).r * (1.0 - bigText));
    }
    let edgeWidth = max(strokeShare * 0.35, 1.2 / px);
    alpha = max(alpha, sstep(0.0, -edgeWidth, textureLoad(tDist, p, 0).r));
    let rows = at.y + zoomHalf(tN23, at, full) * 0.06 * px;
    let down = clamp((rows - top) / max(bottom - top, 1.0), 0.0, 1.0);
    let low = sstep(0.12, 1.0, down) * bigText;
    lit = lit * (1.0 - (0.25 + 0.75 * shade) * 0.68 * low) + 0.10 * (1.0 - sstep(0.0, 0.5, down)) * lit;
    lit = clamp(lit, 0.0, 1.0);
    return vec4<f32>(alpha, lit, openness, low);
}
"""

_PAINT = """
struct U { a: vec4<f32>, b: vec4<f32>, c: vec4<f32>, d: vec4<f32>, e: vec4<f32>, f: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tState: texture_2d<f32>;
fn srgb1(v: f32) -> f32 {
    let c = clamp(v, 0.0, 1.0);
    return select(c * 12.92, 1.055 * pow(c, 1.0 / 2.4) - 0.055, c > 0.0031308);
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let s = textureLoad(tState, p, 0);
    let alpha = s.r;
    let lit = s.g;
    let openness = s.b;
    let low = s.a;
    let storm = u.a.z;
    let shade = u.a.w;
    let warm = u.b.w;
    let grey = u.c.w;
    let night = u.d.w;
    let sunlit = u.b.rgb;
    let shadow = u.c.rgb;
    let deep = u.d.rgb;
    let sky = u.e.rgb;
    let ink = u.f.rgb;
    let white = vec3<f32>(1.0);
    let tone0 = clamp(lit * 1.08, 0.0, 1.0);
    let tone1 = tone0 * tone0 * (3.0 - 2.0 * tone0) * 0.55 + tone0 * 0.45;
    let tone = pow(tone1, 1.05 - 0.12 * warm - 0.35 * grey);
    let base = clamp(shade * 1.5 * (0.6 * low + 0.55 * (1.0 - openness)) * (1.0 - tone), 0.0, 1.0);
    var colour = shadow + (deep - shadow) * base;
    colour = colour + (sunlit - colour) * tone;
    colour = colour + (sky * 0.6 + white * 0.4 - colour) * (0.16 * openness * (1.0 - tone) * (1.0 - 0.7 * warm) * (1.0 - night));
    if (storm > 0.0) {
        let slate = vec3<f32>(0.36, 0.42, 0.54);
        let clipped = clamp(slate * (1.45 - 1.05 * low), vec3<f32>(0.0), vec3<f32>(1.0));
        colour = colour * (1.0 - storm * (vec3<f32>(1.0) - clipped));
    }
    colour = clamp(colour, vec3<f32>(0.0), vec3<f32>(1.0)) * ink;
    let outv = vec3<f32>(srgb1(colour.r), srgb1(colour.g), srgb1(colour.b)) * alpha;
    return vec4<f32>(outv, alpha);
}
"""

_DROP = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tAlpha: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let size = vec2<i32>(i32(u.a.x), i32(u.a.y));
    let at = vec2<f32>(f32(p.x), f32(p.y) - u.a.z);
    return vec4<f32>(shiftAt(tAlpha, size, at), 0.0, 0.0, 0.0);
}
"""

_COMPOSE = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tCloud: texture_2d<f32>;
@group(0) @binding(2) var tDrop: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let W = i32(u.a.x);
    let H = i32(u.a.y);
    let margin = u.a.z;
    let bigText = u.a.w;
    let cloud = textureLoad(tCloud, p, 0);
    let drop = textureLoad(tDrop, p, 0).r;
    let underA = drop * (0.22 + 0.2 * (1.0 - bigText));
    let under = vec4<f32>(vec3<f32>(0.04, 0.08, 0.17) * underA, underA);
    var outv = cloud + under * (1.0 - cloud.a);
    let fy = clamp(min(f32(p.y), f32(H - 1 - p.y)) / margin, 0.0, 1.0);
    let fx = clamp(min(f32(p.x), f32(W - 1 - p.x)) / margin, 0.0, 1.0);
    outv = clamp(outv * (fy * fx), vec4<f32>(0.0), vec4<f32>(1.0));
    outv = floor(outv * 255.0 + 0.5) / 255.0;
    return outv;
}
"""

for _name, _source in [('packfa', _PACK_FA), ('broad', _BROAD), ('geo', _GEO), ('lit0', _LIT0), ('packla', _PACK_LA),
                       ('packcov', _PACK_COV), ('lit1', _LIT1), ('lit2', _LIT2), ('lit3', _LIT3), ('zoomfull', _ZOOM_FULL),
                       ('p1', _P1), ('nearpack', _NEAR_PACK), ('drift', _DRIFT), ('p2', _P2), ('finish', _FINISH),
                       ('paint', _PAINT), ('drop', _DROP), ('compose', _COMPOSE)]:
	gpu._PROGRAMS[_name] = _BIL + _source


def _sizes(p):
	return p['height'], p['width'], p['sh'], p['sw']


def _render(engine, canvas, puff, detail, wisps, softness, shade, storm):
	p = _prepare(engine, canvas, puff, detail, wisps, softness, shade, storm)
	height, width, sh, sw = _sizes(p)
	px, u, f, big_text, grand = p['px'], p['u'], p['f'], p['big_text'], p['grand']
	light = p['light']
	rho = _volume(engine, p)

	lx, ly, lz = light.toward
	lz *= 0.55
	norm = float(np.sqrt(lx * lx + ly * ly + lz * lz)) or 1.0
	lx, ly, lz = lx / norm, ly / norm, lz / norm
	sun_tau = cloud._carry(rho / np.float32(0.032 * u), (lx, ly, lz))
	sky_tau = cloud._carry(rho / np.float32(0.11 * u), (0.0, -0.94, 0.34))
	sun = 0.62 * np.exp(-sun_tau) + 0.38 * np.exp(-0.22 * sun_tau)
	openness = np.exp(-sky_tau)
	zs = np.arange(-p['half'], p['half'] + 1, dtype=np.float32)
	step = np.float32(1 / max(0.014 * u, 0.6))
	tau = rho * step
	before = np.cumsum(tau[::-1], axis=0)[::-1] - tau
	seen = np.exp(-before) * (1 - np.exp(-tau))
	alpha = seen.sum(0)
	weight = alpha + 1e-5
	sun = ((seen * sun).sum(0) / weight).astype(np.float32)
	openness = ((seen * openness).sum(0) / weight).astype(np.float32)
	front = ((seen * zs[:, None, None]).sum(0) / weight).astype(np.float32)
	alpha = alpha.astype(np.float32)

	low_sun = max(float(np.clip((0.6 + ly) * 2.2, 0, 1)), 0.5 * float(1 - np.clip(light.level / 0.8, 0, 1)))

	txs = engine.upload('cloud~s_signed', p['s_signed'])
	txl = engine.upload('cloud~s_local', p['s_local'])
	txloose = engine.upload('cloud~loose', p['loose'])
	txalpha = engine.upload('cloud~alpha', alpha)
	txfront = engine.upload('cloud~front', front)
	txsun = engine.upload('cloud~sun', sun)
	txopen = engine.upload('cloud~open', openness)
	txhalf = {name: engine.upload(f'cloud~{name}', noise) for name, noise in p['noises'].items()}
	txside = engine.upload('cloud~side', p['lit_side'])
	txsigned = engine.upload('cloud~signed', p['signed'])
	txallowed = engine.upload('cloud~allowed', p['allowed'])
	txmask = engine.upload('cloud~mask', canvas.mask.astype(np.float32))
	txdist = engine.upload('cloud~dist', canvas.distance.astype(np.float32))

	enc = engine.begin()
	one = gpu._u(1.0)
	s1 = max(0.012 * u, 0.7)
	s2 = 0.035 * u
	s3 = max(0.02 * u, 1.0)
	s4 = max(0.004 * u, 0.5)
	s5 = max(0.022 * u, 1.0)
	s6 = max(0.045 * u, 1.0)
	s7 = max(0.014 * u, 0.6)

	fa = engine.target('cloud~fa', sw, sh)
	engine.draw(enc, 'packfa', fa, textures=(txalpha, txfront), uniform=one)
	fa1 = engine.blur(enc, fa, 'cloud~fa1', s1)
	fa2 = engine.blur(enc, fa, 'cloud~fa2', s2)
	broad0 = engine.target('cloud~broad0', sw, sh)
	engine.draw(enc, 'broad', broad0, textures=(txs, txl), uniform=one)
	broad = engine.blur(enc, broad0, 'cloud~broad', s3)
	geo = engine.target('cloud~geo', sw, sh)
	engine.draw(enc, 'geo', geo, textures=(fa1, fa2, broad), uniform=gpu._u(sw, sh, u, 0, lx, ly, lz, 0))
	lit0 = engine.target('cloud~lit0', sw, sh)
	engine.draw(enc, 'lit0', lit0, textures=(geo, txsun, txalpha), uniform=one)
	la4 = engine.blur(enc, lit0, 'cloud~la4', s4)
	lit1 = engine.target('cloud~lit1', sw, sh)
	engine.draw(enc, 'lit1', lit1, textures=(la4,), uniform=one)
	lit1p = engine.target('cloud~lit1p', sw, sh)
	engine.draw(enc, 'packla', lit1p, textures=(lit1, txalpha), uniform=one)
	lit1b = engine.blur(enc, lit1p, 'cloud~lit1b', s5)
	lit2 = engine.target('cloud~lit2', sw, sh)
	engine.draw(enc, 'lit2', lit2, textures=(lit1, lit1b), uniform=one)
	if low_sun > 0:
		lit2p = engine.target('cloud~lit2p', sw, sh)
		engine.draw(enc, 'packla', lit2p, textures=(lit2, txalpha), uniform=one)
		lit2b = engine.blur(enc, lit2p, 'cloud~lit2b', s6)
		lit3 = engine.target('cloud~lit3', sw, sh)
		engine.draw(enc, 'lit3', lit3, textures=(lit2, lit2b, geo), uniform=gpu._u(low_sun))
	else:
		lit3 = lit2
	litcov0 = engine.target('cloud~litcov0', sw, sh)
	engine.draw(enc, 'packcov', litcov0, textures=(lit3, txalpha), uniform=one)
	litcov = engine.blur(enc, litcov0, 'cloud~litcov', 0.6)
	open0 = engine.target('cloud~open0', sw, sh)
	engine.draw(enc, 'packla', open0, textures=(txopen, txalpha), uniform=one)
	openb = engine.blur(enc, open0, 'cloud~openb', s7)

	state = engine.target('cloud~state', width, height)
	engine.draw(enc, 'p1', state, uniform=gpu._u(width, height, f, px, u, big_text, grand, detail, softness, 0, 0, 0),
	            textures=(txalpha, txloose, litcov, openb, txhalf['n14'], txhalf['n15'], txhalf['n18'], txhalf['n19'],
	                      txhalf['grit'], txside))
	near0 = engine.target('cloud~near0', sw, sh)
	engine.draw(enc, 'nearpack', near0, textures=(state,), uniform=gpu._u(width, height, 1.0))
	near = engine.blur(enc, near0, 'cloud~near', 0.03 * u)
	fibres = engine.target('cloud~fibres', width, height)
	engine.draw(enc, 'zoomfull', fibres, textures=(txhalf['fibres'],), uniform=gpu._u(width, height, 1.0))
	if wisps > 0 and big_text > 0.3:
		drift0 = engine.target('cloud~drift0', width, height)
		engine.draw(enc, 'drift', drift0, textures=(state,), uniform=gpu._u(width, height, px, wisps))
		driftb = engine.blur(enc, drift0, 'cloud~drift', 0.012 * px)
		wisp = engine.target('cloud~wisp', width, height)
		engine.draw(enc, 'p2', wisp, uniform=gpu._u(width, height, px, wisps, 0, 0, 0, 0),
		            textures=(state, driftb, near, fibres, txhalf['n27'], txhalf['n28'], txhalf['n29']))
		state2 = wisp
	else:
		state2 = state

	finished = engine.target('cloud~finished', width, height)
	engine.draw(enc, 'finish', finished, uniform=gpu._u(width, height, px, p['stroke_share'], big_text, shade, p['top'], p['bottom']),
	            textures=(state2, txsigned, txallowed, txmask, txdist, txhalf['n23']))

	night = float(1 - np.clip(light.level / 0.8, 0, 1))
	grey = float(np.clip(light.overcast, 0, 1))
	key = np.asarray(light.key, np.float32)
	sky = np.asarray(light.ambient, np.float32)
	white = np.ones(3, np.float32)
	warm = float(np.clip((key[0] - key[2] - 0.2) / 0.5, 0, 1))
	sunlit = white + (key - white) * (0.12 + 0.72 * warm)
	sunlit = sunlit * (1 - warm) + cloud._linear((1.0, 0.845, 0.69)) * warm
	sunlit = sunlit * (1 - grey) + cloud._linear((0.955, 0.965, 0.98)) * grey
	shadow = sky * 0.48 + white * 0.025
	shadow = shadow * (1 - warm) + cloud._linear((0.52, 0.50, 0.69)) * warm
	shadow = shadow * (1 - grey) + cloud._linear((0.64, 0.68, 0.75)) * grey
	deep = shadow * np.array((0.68, 0.70, 0.76), np.float32)
	if night > 0:
		sunlit = sunlit * (1 - night) + cloud._linear((0.74, 0.82, 0.96)) * night
		shadow = shadow * (1 - night) + cloud._linear((0.27, 0.34, 0.50)) * night
		deep = deep * (1 - night) + cloud._linear((0.17, 0.22, 0.36)) * night
	ink = cloud._linear(canvas.ink)
	painted = engine.target('cloud~painted', width, height)
	engine.draw(enc, 'paint', painted, textures=(finished,), uniform=gpu._u(
		width, height, storm, shade,
		*sunlit, warm,
		*shadow, grey,
		*deep, night,
		*sky, 0.0,
		*ink, 0.0))
	blurred = engine.blur(enc, finished, 'cloud~shadowblur', 0.03 * px)
	drop = engine.target('cloud~drop', width, height)
	engine.draw(enc, 'drop', drop, textures=(blurred,), uniform=gpu._u(width, height, 0.018 * px, 0))
	margin = max(int(0.03 * px), 2)
	out = engine.target('cloud~out', width, height, 'rgba8unorm')
	engine.draw(enc, 'compose', out, textures=(painted, drop), uniform=gpu._u(width, height, margin, big_text))
	raw = engine.read8(enc, out)
	return raw.astype(np.float32) / 255.0


def render_gpu(canvas, puff=0.7, detail=0.6, wisps=0.5, softness=0.5, shade=0.55, storm=0.0) -> np.ndarray:
	"""`cloud.render` on the GPU (same result, premultiplied RGBA float H x W x 4); needs an adapter."""
	engine = gpu.engine()
	if engine is None:
		raise RuntimeError('no wgpu adapter')
	with engine.lock:
		return _render(engine, canvas, puff, detail, wisps, softness, shade, storm)
