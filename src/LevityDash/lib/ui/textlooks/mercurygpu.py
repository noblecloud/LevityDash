"""`mercury` on the GPU: the room in the mirror, the lamp, the rim and the shadows in WGSL; the shape and the swell stay on the CPU.

See `gpu.py` for the substrate. `render_gpu(canvas, **settings)` has the same result and contract as `mercury.render`
(premultiplied RGBA float, H x W x 4).

What stays on the CPU, and why:

- the enlarged working canvas (`k > 1` on small labels), the outline (`_signed`) and the swell (`_swell`: a sparse
  Poisson solve): distance transforms and a sparse linear system, shape work over the letters, not per pixel;
- the smooth noise that roughens the surface (`canvas.noise`) and the gradient (`np.gradient`): numpy over slices;
- the loose beads' placement (`_place_drops`) and their stamping into the slope and the outline: a seeded list of beads,
  each in its own window;
- the two contact-shadow blurs (`nd.gaussian_filter` of the coverage, one shifted away from the light): scipy's gaussian
  over slices.

Everything per-pixel after those fields exist — the normal and the mirrored direction, the made-up room looked up in it,
the rim seeing the card, the lamp, the sRGB write, the shadows laid under and the frame fade — runs in WGSL here.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as nd

from . import gpu, mercury, water
from . import smoothstep

__all__ = ['render_gpu']


_SHADE = """
struct U {
    a: vec4<f32>,   // width, height, px, contrast
    b: vec4<f32>,   // tint, level, 0, 0
    c: vec4<f32>,   // ink rgb, 0
    d: vec4<f32>,   // key rgb, 0
    e: vec4<f32>,   // sky rgb, 0
    f: vec4<f32>,   // toward x, y, z, 0
};
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tA: texture_2d<f32>;   // solid, nx, ny, cover
@group(0) @binding(2) var tB: texture_2d<f32>;   // near, far, 0, 0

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
fn over(top: vec4<f32>, under: vec4<f32>) -> vec4<f32> {
    return top + under * (1.0 - top.a);
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let width = u.a.x;
    let height = u.a.y;
    let px = u.a.z;
    let contrast = u.a.w;
    let tint = u.b.x;
    let level = u.b.y;
    let ink = u.c.rgb;
    let key = u.d.rgb;
    let sky = u.e.rgb;
    let tx = u.f.x;
    let ty = u.f.y;
    let tz = u.f.z;
    let steel = vec3<f32>(0.86, 0.90, 0.97);
    let white = vec3<f32>(1.0);

    let aa = textureLoad(tA, p, 0);
    let bb = textureLoad(tB, p, 0);
    let solid = aa.r;
    let nx0 = aa.g;
    let ny0 = aa.b;
    let cover = aa.a;
    let near = bb.r;
    let far = bb.g;

    let nz = 1.0 / sqrt(1.0 + nx0 * nx0 + ny0 * ny0);
    let nx = nx0 * nz;
    let ny = ny0 * nz;
    // the eye looks straight in; what it sees is the room in the mirrored direction, the room tipped a little
    let rx = 2.0 * nz * nx;
    let ry = 2.0 * nz * ny;
    let rz = 2.0 * nz * nz - 1.0;
    let tip = 0.36;
    let up = -ry * cos(tip) + rz * sin(tip);
    let tgx = select(-1.0, 1.0, tx > 0.0);
    let side = rx * tgx;

    // the made-up room
    let ceiling = steel * (0.55 + 0.25 * key + 0.20 * sky);
    let dark = vec3<f32>(0.020, 0.022, 0.030) * (1.0 + 5.0 * (1.0 - contrast)) + ink * 0.05 * tint;
    let middle = steel * 0.42 * (1.0 - 0.45 * tint) + ink * 0.30 * tint;
    let floor = steel * 0.30 * (1.0 - tint) + ink * 0.62 * tint;
    var colour = mix(middle, ceiling, sstep(0.10, 0.50, up));
    // the far wall under the ceiling light: the dark band that makes metal look like metal
    colour = mix(colour, dark, sstep(0.02, -0.10, up) * (0.55 + 0.45 * contrast));
    colour = mix(colour, floor, sstep(-0.34, -0.72, up));
    // above the ceiling light the room goes dim again
    colour = mix(colour, dark * 2.0 + steel * 0.10, sstep(0.86, 0.97, up) * 0.75);
    // a window on the side the light comes from
    let window = sstep(0.30, 0.42, side) * sstep(0.78, 0.66, side) * sstep(0.16, 0.26, up) * sstep(0.80, 0.70, up);
    colour = colour + window * (0.5 + 0.5 * key) * 0.9;

    // close to the rim the metal sees the card it lies on
    let rim = exp(-max(solid, 0.0) / max(0.012 * px, 0.8));
    colour = colour * (1.0 - 0.45 * rim) + ink * (0.30 * tint * rim);
    // the lamp itself, small and hot
    let norm = sqrt(tx * tx + ty * ty + tz * tz);
    let lx = tx / norm;
    let ly = ty / norm;
    let lz = tz / norm;
    let hot = clamp(rx * lx + ry * ly + rz * lz, 0.0, 1.0);
    colour = colour + (pow(hot, 90.0) * 1.6 + pow(hot, 14.0) * 0.10) * (0.6 + 0.4 * key);
    colour = colour * (0.90 + 0.10 * level);

    var outv = vec4<f32>(srgb3(colour) * cover, cover);
    // contact shadow, tight, then a soft one away from the light
    let shade = clamp(0.45 * near + 0.45 * far, 0.0, 1.0) * (1.0 - cover);
    outv = over(outv, vec4<f32>(0.0, 0.0, 0.0, shade));

    let ramp = max(0.02 * px, 2.0);
    let fadeY = clamp(min(f32(p.y), height - 1.0 - f32(p.y)) / ramp, 0.0, 1.0);
    let fadeX = clamp(min(f32(p.x), width - 1.0 - f32(p.x)) / ramp, 0.0, 1.0);
    return outv * (fadeY * fadeX);
}
"""


def _pack(engine, name: str, *channels):
	h, w = channels[0].shape
	planes = [np.asarray(c, np.float32) for c in channels] + [np.zeros((h, w), np.float32)] * (4 - len(channels))
	data = np.ascontiguousarray(np.stack(planes[:4], axis=-1), np.float32)
	target = engine.target(name, w, h, 'rgba32float')
	engine.queue.write_texture({'texture': target.texture, 'mip_level': 0, 'origin': (0, 0, 0)}, data,
	                           {'offset': 0, 'bytes_per_row': w * 16, 'rows_per_image': h}, (w, h, 1))
	return target


def _prepare(canvas, beads, contrast, tint, ripple):
	k = max(1, int(np.ceil(150 / canvas.px)))   # small labels are worked out larger, or the bands break into steps
	px = float(canvas.px) * k
	mask = nd.zoom(canvas.mask, k, order=1, grid_mode=True, mode='nearest') if k > 1 else canvas.mask
	height, width = mask.shape
	big = type(canvas)(mask, px, canvas.ink, canvas.light, canvas.seed)
	light = canvas.light
	half = max(big.stroke * px, 1.0)

	# the outline with its corners pulled in
	soft = max(min(0.30 * big.stroke, 0.022) * px, 0.5)
	sdf = water._signed(np.clip((nd.gaussian_filter(mask, soft) - 0.47) * max(soft * 2.2, 1) + 0.5, 0, 1))
	sdf = nd.gaussian_filter(sdf, max(0.005 * px, 0.5))
	solid = sdf.copy()

	# the swell of the metal, solved small
	scale = min(1.0, 150.0 / px)
	small = nd.zoom(sdf, scale, order=1) if scale < 1 else sdf
	u = water._swell(small > 0) / (scale * scale)
	if scale < 1:
		u = nd.map_coordinates(u, np.broadcast_arrays(np.linspace(0, u.shape[0] - 1, height)[:, None], np.linspace(0, u.shape[1] - 1, width)[None]), order=1)
	bead = np.sqrt(np.maximum(np.minimum(u, np.maximum(sdf, 0) * 2.2 * half), 0))
	bead = nd.gaussian_filter(bead, max(0.010 * px, 0.7))
	bead = bead * (1 + 0.10 * ripple * big.noise(0.34, 5)) + ripple * 0.0035 * px * big.noise(0.16, 6) * np.clip(sdf / half, 0, 1)
	gy, gx = np.gradient(bead)
	steep = 1.05
	nx, ny = -gx * steep, -gy * steep

	# loose beads: round caps with the same metal
	for cx, cy, rx, ry, _ in water._place_drops(big, sdf, beads):
		r = (rx + ry) / 2
		if r < 2.2 * k:   # on the screen only a speck
			continue
		pad = int(r) + 3
		window = (slice(max(int(cy) - pad, 0), min(int(cy) + pad + 1, height)), slice(max(int(cx) - pad, 0), min(int(cx) + pad + 1, width)))
		yy, xx = np.mgrid[window].astype(np.float32)
		dx, dy = (xx - cx) / r, (yy - cy) / r
		rho = np.hypot(dx, dy)
		d = (1 - rho) * r
		mine = d > np.maximum(solid[window], -1.5)
		rise = 1 / np.sqrt(np.maximum(1 - np.minimum(rho, 0.97) ** 2, 0.05))
		nx[window] = np.where(mine, dx * rise, nx[window])
		ny[window] = np.where(mine, dy * rise, ny[window])
		solid[window] = np.where(mine, d, solid[window])

	cover = np.clip(solid + 0.5, 0, 1)
	# contact shadows: tight, then a soft one away from the light
	flat = max(float(np.hypot(light.toward[0], light.toward[1])), 1e-3)
	drop = 0.030 * px
	near = nd.gaussian_filter(cover, 0.010 * px)
	far = nd.gaussian_filter(nd.shift(cover, (-light.toward[1] / flat * drop, -light.toward[0] / flat * drop), order=1), 0.030 * px)

	ink = water._linear(canvas.ink)
	key = np.asarray(light.key, np.float32)
	sky = np.asarray(light.ambient, np.float32)
	return dict(k=k, px=px, height=height, width=width, contrast=float(contrast), tint=float(tint), level=float(light.level),
	            ink=ink, key=key, sky=sky, toward=tuple(float(v) for v in light.toward),
	            solid=solid, nx=nx, ny=ny, cover=cover, near=near, far=far)


def _render(engine, canvas, beads, contrast, tint, ripple):
	p = _prepare(canvas, beads, contrast, tint, ripple)
	k, height, width = p['k'], p['height'], p['width']
	a = _pack(engine, 'mercurygpu~a', p['solid'], p['nx'], p['ny'], p['cover'])
	b = _pack(engine, 'mercurygpu~b', p['near'], p['far'], np.zeros(p['cover'].shape, np.float32), np.zeros(p['cover'].shape, np.float32))
	uniform = gpu._u(
		width, height, p['px'], p['contrast'],
		p['tint'], p['level'], 0.0, 0.0,
		*p['ink'], 0.0,
		*p['key'], 0.0,
		*p['sky'], 0.0,
		*p['toward'], 0.0,
	)
	encoder = engine.begin()
	out = engine.target('mercurygpu~out', width, height, 'rgba8unorm')
	engine.draw(encoder, 'mercuryshade', out, textures=(a, b), uniform=uniform)
	raw = engine.read8(encoder, out).astype(np.float32) / 255.0
	if k > 1:
		raw = raw.reshape(height // k, k, width // k, k, 4).mean((1, 3))
	return raw.astype(np.float32)


gpu._PROGRAMS['mercuryshade'] = _SHADE


def render_gpu(canvas, beads=0.2, contrast=0.75, tint=0.5, ripple=0.4) -> np.ndarray:
	"""`mercury.render` on the GPU (same result, premultiplied RGBA float H x W x 4); needs an adapter."""
	engine = gpu.engine()
	if engine is None:
		raise RuntimeError('no wgpu adapter')
	with engine.lock:
		return _render(engine, canvas, beads, contrast, tint, ripple)
