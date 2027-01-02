"""`neon` on the GPU: the tube, the light it throws on the wall and the shadow in WGSL; the centre line stays on the CPU.

See `gpu.py` for the substrate. `render_gpu(canvas, **settings)` has the same result and contract as `neon.render`
(premultiplied RGBA float, H x W x 4).

What stays on the CPU, and why:

- the centre line (`_centre_lines`: thinning, the graph, the tidy-ups, smoothing): shape work over the letters, a small
  graph of strokes, not per pixel;
- the nearest distance to that line and how far along from an open end (`_nearest`): swept in small windows along the
  strokes, giving the distance, the direction from the line and the distance from an open end;
- the tube's burn (`canvas.noise`), the wall's light (`_wall`: one FFT convolution of the whole line as point sources)
  and the tube's shadow (a shifted gaussian blur of the solid line): all numpy over the whole picture, not per pixel.

Everything per-pixel — the glass and gas across the section, the skin, the room caught on the glass, the glint, the
blacked-out ends and their lip, the halo, the wall's light and the tube's shadow laid over one another — runs in WGSL here.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as nd

from . import gpu, neon, over
from . import smoothstep

__all__ = ['render_gpu']


_SHADE = """
struct U {
    a: vec4<f32>,   // width, height, px, radius
    b: vec4<f32>,   // small, level, overcast, glow
    c: vec4<f32>,   // ends, 0, 0, 0
    d: vec4<f32>,   // gas rgb, 0
    e: vec4<f32>,   // key rgb, 0
    f: vec4<f32>,   // ambient rgb, 0
    g: vec4<f32>,   // toward x, y, z, 0
};
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tA: texture_2d<f32>;   // d, oy, ox, end
@group(0) @binding(2) var tB: texture_2d<f32>;   // burn, wall, shadow, 0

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
    let px = u.a.z;
    let radius = u.a.w;
    let small = u.b.x;
    let level = u.b.y;
    let overcast = u.b.z;
    let glow = u.b.w;
    let ends = u.c.x;
    let gas = u.d.rgb;
    let key = u.e.rgb;
    let ambient = u.f.rgb;
    let tx = u.g.x;
    let ty = u.g.y;
    let tz = u.g.z;
    let white = vec3<f32>(1.0);

    let a = textureLoad(tA, p, 0);
    let b = textureLoad(tB, p, 0);
    let d = a.r;
    let oy = a.g;
    let ox = a.b;
    let end = a.a;
    let burn = b.r;
    let wall = b.g;
    let shadow = b.b;

    let uu = clamp(d / radius, 0.0, 1.0);
    let cover = clamp(radius - d + 0.5, 0.0, 1.0);

    // across the section: glass wall, the coloured gas, the white-hot middle
    let deep = pow(gas, vec3<f32>(1.15)) * 0.55;
    let body = gas * 0.93 + white * 0.015;
    let hot = gas * 0.25 + white * 0.75;
    let inner = sstep(0.93, 0.5, uu);
    let core = exp(-pow(uu / 0.36, 2.2));
    var colour = deep + (body - deep) * inner;
    colour = colour + (hot - colour) * core * pow(clamp(burn, 0.0, 1.0), 2.0);
    colour = colour * (0.12 + 0.88 * burn);
    let skin = sstep(0.78, 0.97, uu) * sstep(3.0, 9.0, radius);
    colour = colour * (1.0 - 0.45 * skin);

    // the room caught on the glass
    let length = max(d, 1e-3);
    let nx = ox / length * uu;
    let ny = oy / length * uu;
    let nz = sqrt(1.0 - uu * uu);
    let halfv = normalize(vec3<f32>(tx, ty, tz + 1.0));
    let shine = pow(clamp(nx * halfv.x + ny * halfv.y + nz * halfv.z, 0.0, 1.0), 60.0);
    let skyv = pow(clamp(-nx * halfv.x - ny * halfv.y + nz * halfv.z, 0.0, 1.0), 24.0) * sstep(0.55, 0.85, uu);
    let fine = sstep(2.0, 6.0, radius);
    let soft = 1.0 - 0.55 * overcast;
    let room = fine * (0.2 + 0.8 * level);
    colour = colour + key * (shine * room * 0.5 * soft) + ambient * (skyv * room * 0.12);

    // the long glint every photograph of a tube has
    let side = clamp((ox * tx + oy * ty) / length / max(sqrt(tx * tx + ty * ty), 1e-3), 0.0, 1.0);
    let glint = exp(-pow((uu - 0.68) / 0.085, 2.0)) * side * side * fine * (0.16 + 0.34 * level) * soft;
    colour = colour + (white * 0.6 + key * 0.4 - colour) * glint;

    // blocked-out ends: black paint over the last of the glass
    var lit = 1.0;
    if (ends > 0.0) {
        let paint = sstep(0.7, -0.7, end - radius * (1.15 - 0.75 * small)) * ends * sstep(1.6, 3.5, radius) * (1.0 - 0.7 * sstep(110.0, 40.0, px));
        let black = 0.006 + ambient * ((0.015 + 0.02 * level) * nz + 0.09 * level * skyv) + key * (shine * room * 0.25);
        let lip = exp(-pow((end - radius * (1.4 - 0.75 * small)) / (radius * 0.28), 2.0)) * ends * fine;
        colour = colour + (hot - colour) * (lip * 0.25);
        colour = colour + (black - colour) * paint;
        lit = 1.0 - paint;
    }

    let tube = vec4<f32>(srgb3(colour) * cover, cover);

    // the wall
    let strength = glow * (0.62 - 0.34 * level);
    let outFrom = max(d - radius, 0.0);
    var halo = exp(-outFrom / (radius * 0.55)) * burn * glow * (0.34 - 0.18 * level);
    if (d >= radius * 2.0 + 2.0) {
        halo = 0.0;
    }
    halo = halo * sstep(radius * 2.0 + 2.0, radius * 1.4, d);
    let amount = wall * strength + halo;
    let alpha = clamp(srgb1(amount * 0.62), 0.0, 0.85);
    let tint = srgb3(gas + (white - gas) * (0.08 * sstep(0.15, 0.7, amount)));
    let glowLayer = vec4<f32>(tint * alpha, alpha);

    let drop = shadow * (0.22 + 0.3 * level * (1.0 - 0.35 * overcast));
    let shadowLayer = vec4<f32>(0.0, 0.0, 0.0, drop);

    let outv = over(tube, over(glowLayer, shadowLayer));
    return clamp(outv, vec4<f32>(0.0), vec4<f32>(1.0));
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


def _prepare(canvas, colour, tube, glow, reach, flicker, ends, outline):
	px, shape, light = canvas.px, canvas.shape, canvas.light
	radius = max(float(tube) * px, min(0.058 * px, 2.3))
	reach = min(float(reach), 0.45)
	mask = canvas.mask
	if outline >= 0.5:
		inside = mask > 0.5
		ring = inside & ~nd.binary_erosion(inside, iterations=max(int(np.ceil(radius * 3.2)), 2))
		mask = ring.astype(np.float32)
	lines = neon._centre_lines(mask, px, radius)
	radius *= float(np.interp(px, (40, 110, 180), (1.7, 1.35, 1.0)))
	small = float(smoothstep(180, 60, px))
	if not lines:
		return dict(empty=True, shape=shape, px=px)
	gas = neon._gas(colour, canvas.ink)
	level = float(light.level)

	d, oy, ox, end = neon._nearest(shape, lines, max(radius / 3, 1.5), radius * 2 + 3)
	u = np.clip(d / radius, 0, 1)
	cover = np.clip(radius - d + 0.5, 0, 1)

	# how hard each stretch burns: always a little uneven, much more with flicker
	wander = canvas.noise(0.3, salt=3)
	burn = 1 + 0.045 * np.clip(wander, -2, 2)
	if flicker > 0:
		burn = burn - float(flicker) * 0.75 * smoothstep(-0.2, 1.4, canvas.noise(0.22, salt=4, octaves=2))
	burn = np.clip(burn, 0.12, 1.1).astype(np.float32)

	wall = neon._wall(shape, lines, burn, px, reach)

	# the tube's shadow, thrown down and a little away from the light
	tx = light.toward[0]
	drop = (radius * 1.15, -float(tx) * radius * 0.5)
	solid = np.clip(radius * 1.05 - d + 0.5, 0, 1)
	shadow = nd.gaussian_filter(nd.shift(solid, drop, order=1), radius * 0.55)

	key, ambient = np.asarray(light.key, np.float32), np.asarray(light.ambient, np.float32)
	return dict(empty=False, shape=shape, px=px, radius=radius, small=small, level=level,
	            overcast=float(light.overcast), glow=float(glow), ends=float(ends), gas=gas, key=key, ambient=ambient,
	            toward=tuple(float(v) for v in light.toward), d=d, oy=oy, ox=ox, end=end, burn=burn, wall=wall, shadow=shadow)


def _render(engine, canvas, colour, tube, glow, reach, flicker, ends, outline):
	p = _prepare(canvas, colour, tube, glow, reach, flicker, ends, outline)
	height, width = p['shape']
	if p['empty']:
		return np.zeros((height, width, 4), np.float32)
	a = _pack(engine, 'neongpu~a', p['d'], p['oy'], p['ox'], p['end'])
	b = _pack(engine, 'neongpu~b', p['burn'], p['wall'], p['shadow'], np.zeros(p['d'].shape, np.float32))
	uniform = gpu._u(
		width, height, p['px'], p['radius'],
		p['small'], p['level'], p['overcast'], p['glow'],
		p['ends'], 0.0, 0.0, 0.0,
		*p['gas'], 0.0,
		*p['key'], 0.0,
		*p['ambient'], 0.0,
		*p['toward'], 0.0,
	)
	encoder = engine.begin()
	out = engine.target('neongpu~out', width, height, 'rgba8unorm')
	engine.draw(encoder, 'neonshade', out, textures=(a, b), uniform=uniform)
	raw = engine.read8(encoder, out)
	return raw.astype(np.float32) / 255.0


gpu._PROGRAMS['neonshade'] = _SHADE


def render_gpu(canvas, colour='', tube=0.042, glow=0.55, reach=0.42, flicker=0.0, ends=1.0, outline=0.0, volume=0.0) -> np.ndarray:
	"""`neon.render` on the GPU (same result, premultiplied RGBA float H x W x 4); needs an adapter."""
	if volume > 0:   # the haze is only drawn by the CPU picture
		return neon.render(canvas, colour=colour, tube=tube, glow=glow, reach=reach, flicker=flicker, ends=ends, outline=outline, volume=volume)
	engine = gpu.engine()
	if engine is None:
		raise RuntimeError('no wgpu adapter')
	with engine.lock:
		return _render(engine, canvas, colour, tube, glow, reach, flicker, ends, outline)
