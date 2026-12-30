"""`wood` on the GPU: the bed, every stick's pixels, its contact shadow, the buds and the finishing in WGSL.

What stays on the CPU (see `gpu.py`): the outline's distance field and the zoom that supersamples it, the thinning and
branch walk over the letters' skeleton, the seeded list of sticks, twigs, knots and buds (with the small sampling loops
that place them), the smooth inside field the bed and the twigs lean on, and the wave tables. Everything per pixel of
the picture — the bed's bark, each capsule's coverage, grain, knots, cylinder lighting, cut ends, the shadow it lays on
what is under it, the composite, the buds, the averaging of the supersamples and the shadow the whole number throws on
the card — runs in WGSL here.

`render_gpu(canvas, **settings)` has the same result and contract as `wood.render` (premultiplied RGBA float, H x W x 4).
"""
from __future__ import annotations

import re

import numpy as np
from scipy import ndimage as nd
from scipy.ndimage import gaussian_filter1d

from . import gpu, smoothstep
from . import wood

__all__ = ['render_gpu']

_STICK_TARGET = re.compile(r'^wood~(?:ra|rb|shs|sh)(\d+)')


def _prepare(canvas, build, bundle, thick, bend, bark, knots, twigs, buds, tint, warm, cut):
	"""Everything the CPU decides about the picture: sizes, light, colour, the skeleton, the sticks, twigs and buds."""
	light = canvas.light
	k = max(1, min(4, int(np.ceil(160 / canvas.px))))
	px = float(canvas.px) * k
	height, width = canvas.shape[0] * k, canvas.shape[1] * k
	d = canvas.distance if k == 1 else nd.zoom(canvas.distance, k, order=1, grid_mode=True, mode='nearest').astype(np.float32)
	inside = (-d * px).astype(np.float32)
	S = max(float(canvas.stroke) * px, 1.5)
	twigs_style = str(build).strip().lower() == 'twigs'
	small = 1.0 - smoothstep(45, 170, canvas.px)
	tiny = 1.0 - smoothstep(40, 85, canvas.px)
	detail = 1.0 + 1.2 * small
	n = int(np.clip(round(bundle), 1, 6))
	if twigs_style:
		n = max(2, n)
		R = min(0.95 * S, thick * 1.30 * S / n * 0.55)
	else:
		R = min(0.95 * S, thick * 1.30 * S / n)
	R = max(R, 0.8)

	# light and colour
	toward = np.array(light.toward, np.float32)
	toward = toward / (np.linalg.norm(toward) + 1e-9)
	toward = tuple(float(v) for v in toward)
	key_l = np.array(light.key, np.float32)
	sky = np.array(light.ambient, np.float32)
	night = 1.0 - float(light.level)
	overcast = float(light.overcast)
	flat = float(np.hypot(toward[0], toward[1]))
	shadow_dir = np.array((-toward[0] / flat, -toward[1] / flat), np.float32) if flat > 0.05 else np.array((0.0, 1.0), np.float32)
	grey = tuple(wood._linear(c) for c in wood._GREY)
	warmc = tuple(wood._linear(c) for c in wood._WARM)
	warmth = float(np.clip(warm, 0, 1))
	palette = tuple(g + (w - g) * warmth for g, w in zip(grey, warmc))
	ink = wood._linear(canvas.ink)
	if ink.max() < 0.02:
		ink = np.zeros(3, np.float32)
	tintf = ((1.0 - tint) + tint * ink / max(float(ink.max()), 0.15)).astype(np.float32)
	params = dict(toward=toward, key=key_l, sky=sky, night=night, overcast=overcast,
		strength=1.8 * (1 - 0.55 * overcast) * (1 - 0.30 * night), level=float(light.level), palette=palette, tintf=tintf,
		bark=float(np.clip(bark, 0, 1.5)), cut=float(np.clip(cut, 0, 1)), shadow_dir=shadow_dir, soft=float(tiny))

	# the bed's waves and the smooth field its normals come from
	soft_inside = nd.gaussian_filter(inside, max(0.12 * S, 1.0))
	gy, gx = np.gradient(soft_inside)
	gn = np.hypot(gx, gy) + 1e-9
	mat_waves = (wood._waves(canvas.rng(20), R, 0.52 * detail, 4, octaves=2),
		wood._waves(canvas.rng(21), R, 0.95 * detail, 3, octaves=1, stretch=10.0, rise=0.25))

	# skeleton and its branches
	scale = min(1.0, 190.0 / canvas.px)
	reduced = nd.zoom(canvas.mask, scale, order=1, grid_mode=True, mode='nearest').astype(np.float32) if scale < 0.999 else canvas.mask
	factor = k / scale
	branches = wood._branches(wood._thin(reduced > 0.5))
	S_sk = S / factor
	prepared = []
	for br in branches:
		pix = np.asarray(br['pixels'], np.float32)
		length = float(np.hypot(*np.diff(pix, axis=0).T).sum()) if len(pix) > 1 else 0.0
		if not br['closed'] and br['junctions'][0] != br['junctions'][1] and length < 0.75 * S_sk:
			continue   # a spur at a rounded corner, not a stroke
		pts = pix[:, ::-1] + 0.5
		if len(pts) == 1:
			prepared.append({'pts': (pts * factor).astype(np.float32), 'closed': False, 'junctions': (False, False), 'dot': True})
			continue
		res = wood._resample((pts * factor).astype(np.float32), 1.0)
		sigma = max(0.10 * S, 0.6 * factor, 1.0)
		if br['closed']:
			res = np.stack((gaussian_filter1d(res[:, 0], sigma, mode='wrap'), gaussian_filter1d(res[:, 1], sigma, mode='wrap')), -1).astype(np.float32)
			if float(np.hypot(*(res[0] - res[-1]))) > 1.5:
				res = np.vstack((res, res[:1]))
		else:
			res = np.stack((gaussian_filter1d(res[:, 0], sigma, mode='nearest'), gaussian_filter1d(res[:, 1], sigma, mode='nearest')), -1).astype(np.float32)
		prepared.append({'pts': res, 'closed': br['closed'], 'junctions': br['junctions'], 'dot': False})

	# the sticks
	rng = canvas.rng(13)
	order_rng = canvas.rng(14)
	span = max(S * 0.90 - R, 0.0)
	if n > 1:
		offsets = np.clip(np.linspace(-1.0, 1.0, n) + rng.uniform(-0.42, 0.42, n) * (2.0 / (n - 1)), -1, 1) * span
	else:
		offsets = np.zeros(1)
	sticks = []
	for br in prepared:
		spine = br['pts']
		closed = br['closed']
		for i in range(n):
			off = float(offsets[i])
			core = spine
			if br['dot']:
				ang = (i + 0.5) * np.pi / n + rng.uniform(-0.4, 0.4)
				dv = np.array((np.cos(ang), np.sin(ang)), np.float32)
				core = np.stack((spine[0], spine[0] + dv * 1.5))
			if closed:
				free = (False, False)
			else:
				t0 = core[1] - core[0]
				t1 = core[-1] - core[-2]
				t0 = t0 / (float(np.hypot(*t0)) + 1e-9)
				t1 = t1 / (float(np.hypot(*t1)) + 1e-9)
				step = max(0.14 * S, 1.0)
				lim0 = rng.uniform(0.25, 0.75) * S if br['junctions'][0] else rng.uniform(0.45, 0.98) * S
				lim1 = rng.uniform(0.25, 0.75) * S if br['junctions'][1] else rng.uniform(0.45, 0.98) * S
				e0 = wood._extend(core[0], -t0, lim0, inside, S, step)
				e1 = wood._extend(core[-1], t1, lim1, inside, S, step)
				if e0 is not None:
					core = np.vstack((e0, core))
				if e1 is not None:
					core = np.vstack((core, e1))
				free = (not br['junctions'][0], not br['junctions'][1])
			dd = np.diff(core, axis=0)
			seg = np.hypot(dd[:, 0], dd[:, 1])
			arc = np.concatenate(([0.0], np.cumsum(seg)))
			L = float(arc[-1]) if len(arc) > 1 else 0.0
			if L < 1.0:
				continue
			tt = arc / L
			tx = np.gradient(core[:, 0])
			ty = np.gradient(core[:, 1])
			tn = np.hypot(tx, ty) + 1e-9
			nx_, ny_ = -ty / tn, tx / tn
			f1, f2 = rng.uniform(0.25, 0.60), rng.uniform(1.4, 2.2)
			p1, p2 = rng.uniform(0, 2 * np.pi), rng.uniform(0, 2 * np.pi)
			amp = bend * (0.70 if twigs_style else 0.32) * S
			prof = np.sin(np.clip(tt, 0, 1) * np.pi) ** 0.75
			bow = amp * prof * (0.70 * np.sin(np.pi * (1.0 + f1) * tt + p1) + 0.30 * np.sin(np.pi * (1.2 + f2) * tt + p2))
			lat = off + bow
			P = np.stack((core[:, 0] + nx_ * lat, core[:, 1] + ny_ * lat), -1).astype(np.float32)
			spacing = max(0.9 * R, 2.0, L / 90.0)
			M = max(2, int(np.ceil(L / spacing)) + 1)
			ki = np.unique(np.round(np.linspace(0, len(P) - 1, M)).astype(int))
			radii = np.maximum(R * rng.uniform(0.84, 1.16) * (0.6 + 0.4 * np.sin(np.clip(tt[ki], 0, 1) * np.pi) ** 0.55), 0.5).astype(np.float32)
			if len(radii) > 3:
				radii *= (1.0 + 0.06 * np.clip(gaussian_filter1d(rng.standard_normal(len(radii)), 1.0), -2, 2)).astype(np.float32)
			knot_list = []
			kn = float(np.clip(knots, 0, 1)) * (1.0 - 0.9 * tiny)
			if kn > 0.08 and R > 1.0 and L > 3.5 * R:
				count = 1 if rng.random() < min(1.0, 0.15 + 0.5 * kn) else 0
				if L > 12 * R and rng.random() < 0.25 * kn:
					count += 1
				for _ in range(count):
					ra = R * rng.uniform(0.45, 0.70)
					knot_list.append((rng.uniform(0.22, 0.78) * L, rng.uniform(-0.30, 0.30) * R, ra, ra * rng.uniform(1.25, 1.75), kn * rng.uniform(0.7, 1.0)))
			sticks.append(dict(P=P[ki], radii=radii, R=R, length=L, knots=knot_list,
				grain=wood._waves(rng, R, 0.52 * detail, 4, octaves=2), furrow=wood._waves(rng, R, 0.95 * detail, 3, octaves=1, stretch=10.0, rise=0.25),
				tone=rng.normal(0.0, 0.07), value=float(np.exp(rng.normal(0.0, 0.09))), depth=float(order_rng.random()),
				free=free))
	sticks.sort(key=lambda spec: spec['depth'])
	for rank, spec in enumerate(sticks):
		spec['rank'] = rank / max(len(sticks) - 1, 1)

	# side twigs
	twig_specs = []
	twig_rng = canvas.rng(16)
	if twigs > 0 and sticks:
		ox, oy = (-gx / gn).astype(np.float32), (-gy / gn).astype(np.float32)
		labels = None
		if inside.shape[0] * inside.shape[1] > 0:
			regions, _ = nd.label(d > 0)
			edge = np.unique(np.concatenate((regions[0], regions[-1], regions[:, 0], regions[:, -1])))
			labels = np.where(np.isin(regions, edge[edge > 0]), 1, 0).astype(np.uint8)
		limit = min(1.10 * S, 0.075 * px)
		for sp in sticks:
			P = sp['P']
			if len(P) < 2:
				continue
			seg = np.diff(P, axis=0)
			mid = len(seg) // 2
			dx, dy = float(seg[mid, 0]), float(seg[mid, 1])
			ln = max(float(np.hypot(dx, dy)), 1e-6)
			side = (-dy / ln, dx / ln)
			out_mid = (wood._sample(ox, P[mid, 0], P[mid, 1]), wood._sample(oy, P[mid, 0], P[mid, 1]))
			if side[0] * out_mid[0] + side[1] * out_mid[1] < 0.25:
				continue
			lam = twigs * (1.0 - 0.5 * tiny) * sp['length'] / (2.8 * S)
			count = int(lam) + (1 if twig_rng.random() < lam - int(lam) else 0)
			for _ in range(min(count, 2 if tiny > 0.5 else 3)):
				at = twig_rng.uniform(0.12, 0.86) * (len(P) - 1)
				i = min(int(at), len(P) - 2)
				f = at - i
				base = P[i] * (1 - f) + P[i + 1] * f
				rad = float(sp['radii'][i]) * (1 - f) + float(sp['radii'][i + 1]) * f
				dx, dy = float(seg[i, 0]), float(seg[i, 1])
				ln = max(float(np.hypot(dx, dy)), 1e-6)
				tx, ty = dx / ln, dy / ln
				sx_, sy_ = -ty, tx
				out_x, out_y = wood._sample(ox, base[0], base[1]), wood._sample(oy, base[0], base[1])
				sign = 1.0 if sx_ * out_x + sy_ * out_y >= 0 else -1.0
				oxs, oys = sx_ * sign, sy_ * sign
				start = base + np.array((oxs, oys), np.float32) * rad * 0.75
				reach = 0.0
				while reach < 1.2 * S and wood._sample(inside, float(start[0]), float(start[1])) > 0.24 * S:
					start = start + np.array((oxs, oys), np.float32) * max(0.06 * S, 1.0)
					reach += max(0.06 * S, 1.0)
				a = np.radians(twig_rng.uniform(30.0, 50.0))
				cands = np.array(((tx * np.cos(a) - ty * np.sin(a), ty * np.cos(a) + tx * np.sin(a)),
					(tx * np.cos(a) + ty * np.sin(a), ty * np.cos(a) - tx * np.sin(a))), np.float32)
				dir_ = cands[int(np.argmax(cands @ np.array((out_x, out_y), np.float32)))]
				dir_ = dir_ / (float(np.hypot(*dir_)) + 1e-9)
				length = limit * twig_rng.uniform(0.45, 1.0)
				tip = start + dir_ * length
				if wood._sample(inside, float(tip[0]), float(tip[1])) > 0.2 * S:
					continue
				if labels is not None:
					far = start + dir_ * (length + 0.6 * R)
					fx_, fy_ = int(np.clip(far[0], 0, width - 1)), int(np.clip(far[1], 0, height - 1))
					if not labels[fy_, fx_]:
						continue
				r_t = max(0.46 * R, 0.8)
				curve = twig_rng.normal(0, 0.10) * length
				midp = start + dir_ * (length * 0.55) + np.array((-dir_[1], dir_[0]), np.float32) * curve
				Pd = np.array((start, midp, tip), np.float32)
				radii = np.array((r_t, r_t * 0.90, max(r_t * 0.60, 0.6)), np.float32)
				twig_specs.append(dict(P=Pd, radii=radii, R=r_t, length=length, knots=[],
					grain=wood._waves(twig_rng, r_t, 0.8 * detail, 3, octaves=1), furrow=wood._waves(twig_rng, r_t, 1.1 * detail, 2, octaves=1, stretch=9.0, rise=0.25),
					tone=twig_rng.normal(0.02, 0.06), value=float(np.exp(twig_rng.normal(0.02, 0.08))), depth=float(twig_rng.random()),
					free=(False, True), tip=tip, dir=dir_))
		twig_specs.sort(key=lambda spec: spec['depth'])
		for rank, spec in enumerate(twig_specs):
			spec['rank'] = 0.55 + 0.45 * rank / max(len(twig_specs) - 1, 1)

	# buds
	bud_list = []
	if buds > 0:
		bud_rng = canvas.rng(17)
		for spec in twig_specs:
			if bud_rng.random() < min(0.95, 0.9 * buds):
				r_b = max(0.70 * spec['R'] * 1.2, 1.4)
				bud_list.append((float(spec['tip'][0]), float(spec['tip'][1]), r_b))
		for spec in sticks:
			if not any(spec['free']) or bud_rng.random() < 1 - min(1.0, 0.35 * buds):
				continue
			end = spec['P'][-1] if spec['free'][1] else spec['P'][0]
			r_b = max(0.42 * spec['R'], 1.3)
			bud_list.append((float(end[0]), float(end[1]), r_b))

	return dict(canvas=canvas, k=k, px=px, height=height, width=width, inside=inside, soft_inside=soft_inside, S=S,
		twigs_style=twigs_style, R=R, detail=detail, params=params, palette=palette, tintf=tintf, mat_waves=mat_waves,
		sticks=sticks, twigs=twig_specs, buds=bud_list)


def _waves_array(waves):
	fes, fss, phs, amps = waves
	return np.stack((fes, fss, phs, amps), -1).astype(np.float32).reshape(-1)


_MAT = """
struct U {
    a: vec4<f32>,
    b: vec4<f32>,
    c: vec4<f32>,
    d: vec4<f32>,
    e: vec4<f32>,
    f: vec4<f32>,
    g: vec4<f32>,
};
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tInside: texture_2d<f32>;
@group(0) @binding(2) var tSoft: texture_2d<f32>;
@group(0) @binding(3) var<storage, read> waves0: array<vec4<f32>>;
@group(0) @binding(4) var<storage, read> waves1: array<vec4<f32>>;
fn sstep(lo: f32, hi: f32, x: f32) -> f32 {
    let t = clamp((x - lo) / (hi - lo), 0.0, 1.0);
    return t * t * (3.0 - 2.0 * t);
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let W = i32(u.a.x);
    let H = i32(u.a.y);
    let S = u.a.z;
    let ins = textureLoad(tInside, p, 0).r;
    let a = select(sstep(0.08 * S, 0.26 * S, ins), sstep(0.72 * S, 0.92 * S, ins), u.a.w > 0.5);
    if (a <= 1e-4) { return vec4<f32>(0.0); }
    let xm = max(p.x - 1, 0);
    let xp = min(p.x + 1, W - 1);
    let ym = max(p.y - 1, 0);
    let yp = min(p.y + 1, H - 1);
    let soft = textureLoad(tSoft, p, 0).r;
    let sxm = textureLoad(tSoft, vec2<i32>(xm, p.y), 0).r;
    let sxp = textureLoad(tSoft, vec2<i32>(xp, p.y), 0).r;
    let sym = textureLoad(tSoft, vec2<i32>(p.x, ym), 0).r;
    let syp = textureLoad(tSoft, vec2<i32>(p.x, yp), 0).r;
    var gx: f32;
    if (p.x == 0) { gx = sxp - soft; }
    else if (p.x == W - 1) { gx = soft - sxm; }
    else { gx = 0.5 * (sxp - sxm); }
    var gy: f32;
    if (p.y == 0) { gy = syp - soft; }
    else if (p.y == H - 1) { gy = soft - sym; }
    else { gy = 0.5 * (syp - sym); }
    let gn = sqrt(gx * gx + gy * gy) + 1e-9;
    let tx = -gy / gn;
    let ty = gx / gn;
    let x = f32(p.x) + 0.5;
    let y = f32(p.y) + 0.5;
    let along = x * tx + y * ty;
    let across = -x * ty + y * tx;
    var n1 = 0.0;
    let c0 = i32(u.b.y);
    for (var i = 0; i < c0; i++) {
        let w = waves0[i];
        n1 += w.w * sin(6.283185307179586 * (w.x * across + w.y * along) + w.z);
    }
    var fur = 0.0;
    let c1 = i32(u.b.z);
    for (var i = 0; i < c1; i++) {
        let w = waves1[i];
        fur += w.w * sin(6.283185307179586 * (w.x * across + w.y * along) + w.z);
    }
    let ridge = exp(-(fur / 0.62) * (fur / 0.62));
    let tt = clamp(0.40 + 0.26 * n1, 0.0, 1.0);
    var rgb: vec3<f32>;
    if (tt < 0.5) {
        rgb = u.c.rgb + (u.d.rgb - u.c.rgb) * (tt * 2.0);
    } else {
        rgb = u.d.rgb + (u.e.rgb - u.d.rgb) * ((tt - 0.5) * 2.0);
    }
    rgb = rgb * (1.0 - 0.34 * u.b.x * ridge);
    rgb = rgb * (u.f.rgb * 0.40 + u.g.rgb * 0.52);
    return vec4<f32>(rgb * a, a);
}
"""

_RSTA = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var<storage, read> segs: array<vec4<f32>>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let px = fc.xy;
    var cov = -1e9;
    var ub = 0.0;
    var eb = 0.0;
    var sb = 0.0;
    let n = i32(u.a.x);
    for (var i = 0; i < n; i++) {
        let a = segs[2 * i];
        let b = segs[2 * i + 1];
        let qx = px.x - a.x;
        let qy = px.y - a.y;
        let t = clamp((qx * a.z + qy * a.w) / (b.x * b.x), 0.0, 1.0);
        let ex = qx - t * a.z;
        let ey = qy - t * a.w;
        let dist = sqrt(ex * ex + ey * ey);
        let r = b.y + (b.z - b.y) * t;
        let c = r - dist;
        if (c > cov) {
            cov = c;
            let nxl = -a.w / b.x;
            let nyl = a.z / b.x;
            let lat = ex * nxl + ey * nyl;
            ub = lat / r;
            eb = lat;
            sb = b.w + t * b.x;
        }
    }
    return vec4<f32>(cov, ub, eb, sb);
}
"""

_RSTB = """
struct U { a: vec4<f32>, b: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tInside: texture_2d<f32>;
@group(0) @binding(2) var<storage, read> segs: array<vec4<f32>>;
fn sstep(lo: f32, hi: f32, x: f32) -> f32 {
    let t = clamp((x - lo) / (hi - lo), 0.0, 1.0);
    return t * t * (3.0 - 2.0 * t);
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let px = fc.xy;
    var cov = -1e9;
    var nxb = 0.0;
    var nyb = 0.0;
    let n = i32(u.a.x);
    for (var i = 0; i < n; i++) {
        let a = segs[2 * i];
        let b = segs[2 * i + 1];
        let qx = px.x - a.x;
        let qy = px.y - a.y;
        let t = clamp((qx * a.z + qy * a.w) / (b.x * b.x), 0.0, 1.0);
        let ex = qx - t * a.z;
        let ey = qy - t * a.w;
        let dist = sqrt(ex * ex + ey * ey);
        let r = b.y + (b.z - b.y) * t;
        let c = r - dist;
        if (c > cov) {
            cov = c;
            nxb = -a.w / b.x;
            nyb = a.z / b.x;
        }
    }
    var alpha = clamp(cov + 0.5, 0.0, 1.0);
    if (u.b.x > 0.5) {
        let g = vec2<i32>(i32(u.a.y) + i32(fc.x), i32(u.a.z) + i32(fc.y));
        alpha = alpha * sstep(0.02 * u.a.w, 0.09 * u.a.w, textureLoad(tInside, g, 0).r);
    }
    return vec4<f32>(alpha, nxb, nyb, 0.0);
}
"""

_COMP = """
struct U {
    a: vec4<f32>,
    b: vec4<f32>,
    c: vec4<f32>,
    d: vec4<f32>,
    e: vec4<f32>,
    f: vec4<f32>,
    g: vec4<f32>,
    h: vec4<f32>,
    i: vec4<f32>,
    j: vec4<f32>,
    k: vec4<f32>,
    l: vec4<f32>,
    m: vec4<f32>,
    n: vec4<f32>,
    o: vec4<f32>,
};
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tPrev: texture_2d<f32>;
@group(0) @binding(2) var tA: texture_2d<f32>;
@group(0) @binding(3) var tB: texture_2d<f32>;
@group(0) @binding(4) var tSh: texture_2d<f32>;
@group(0) @binding(5) var<storage, read> grain: array<vec4<f32>>;
@group(0) @binding(6) var<storage, read> furrow: array<vec4<f32>>;
@group(0) @binding(7) var<storage, read> knots: array<vec4<f32>>;
@group(0) @binding(8) var<storage, read> knotStr: array<f32>;
fn sstep(lo: f32, hi: f32, x: f32) -> f32 {
    let t = clamp((x - lo) / (hi - lo), 0.0, 1.0);
    return t * t * (3.0 - 2.0 * t);
}
fn cutEnd(colour: vec3<f32>, wx: f32, wy: f32, end: vec4<f32>, phase: f32, cut: f32, strength: f32, key: vec3<f32>, sky: vec3<f32>, pal: vec3<f32>) -> vec3<f32> {
    let dx = wx - end.x;
    let dy = wy - end.y;
    let dd = sqrt(dx * dx + dy * dy);
    let m = clamp(sstep(end.z + 0.7, max(end.z - 0.7, 0.2), dd) * min(1.0, cut * 1.7), 0.0, 1.0);
    let qn = dd / end.z;
    let rings = cos(qn * 6.283185307179586 * 2.4 + phase);
    var eg = pal * ((0.74 + 0.28 * rings) * (0.92 + 0.08 * (1.0 - qn)));
    eg = eg * (1.0 - 0.32 * sstep(0.80, 1.0, qn));
    let endCol = eg * (key * (0.86 * strength * 0.52) + sky * 0.42);
    return colour * (1.0 - m) + endCol * m;
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let prev = textureLoad(tPrev, p, 0);
    let ox = i32(u.a.z);
    let oy = i32(u.a.w);
    let bw = i32(u.b.x);
    let bh = i32(u.b.y);
    let q = vec2<i32>(p.x - ox, p.y - oy);
    if (q.x < 0 || q.y < 0 || q.x >= bw || q.y >= bh) { return prev; }
    let sh = textureLoad(tSh, q, 0).r;
    let factor = 1.0 - u.d.w * clamp(sh, 0.0, 1.0);
    var outCol = vec4<f32>(prev.rgb * factor, prev.a);
    let geo = textureLoad(tA, q, 0);
    let cov = geo.x;
    if (cov > -1.0) {
        let bc = textureLoad(tB, q, 0);
        let uc = clamp(geo.y, -1.0, 1.0);
        let ec = geo.z;
        let sc = geo.w;
        var ew = ec;
        var ring = 0.0;
        let nk = i32(u.o.x);
        for (var ki = 0; ki < nk; ki++) {
            let kn = knots[ki];
            let uu = (ec - kn.y) / kn.z;
            let vv = (sc - kn.x) / kn.w;
            let qq = sqrt(uu * uu + vv * vv);
            let blend = sstep(2.2, 1.0, qq);
            ew = ew + blend * ((kn.y + kn.z * qq) - ec);
            let r1 = (qq - 1.0) / 0.17;
            let r2 = (qq - 1.7) / 0.15;
            ring += knotStr[ki] * (exp(-r1 * r1) + 0.55 * exp(-r2 * r2));
        }
        let bark = u.d.x * (1.0 - 0.55 * u.d.z);
        var n1 = 0.0;
        let ng = i32(u.o.y);
        for (var gi = 0; gi < ng; gi++) {
            let w = grain[gi];
            n1 += w.w * sin(6.283185307179586 * (w.x * ew + w.y * sc) + w.z);
        }
        var fur = 0.0;
        let nf = i32(u.o.z);
        for (var fi = 0; fi < nf; fi++) {
            let w = furrow[fi];
            fur += w.w * sin(6.283185307179586 * (w.x * ew + w.y * sc) + w.z);
        }
        let ridge = exp(-(fur / 0.62) * (fur / 0.62));
        let t = 0.47 + u.c.z + 0.10 * (u.c.y - 0.5) + bark * 0.29 * n1 - 0.11 * clamp(ring, 0.0, 2.0);
        let tt = clamp(t, 0.0, 1.0);
        var albedo: vec3<f32>;
        if (tt < 0.5) {
            albedo = u.j.rgb + (u.k.rgb - u.j.rgb) * (tt * 2.0);
        } else {
            albedo = u.k.rgb + (u.l.rgb - u.k.rgb) * ((tt - 0.5) * 2.0);
        }
        albedo = albedo * u.i.rgb;
        albedo = albedo * (1.0 - 0.38 * bark * ridge);
        albedo = albedo * (0.86 + 0.16 * u.c.y) * u.c.w * (1.0 + 0.16 * u.d.z);
        let nz = sqrt(clamp(1.0 - uc * uc, 0.0, 1.0));
        let nx = bc.y * uc;
        let ny = bc.z * uc;
        let ndl = nx * u.f.x + ny * u.f.y + nz * u.f.z;
        let diffuse = pow(clamp((ndl + 0.35) / 1.35, 0.0, 1.0), 1.25);
        let fill = (0.42 + 0.28 * u.e.w) * (0.72 + 0.36 * clamp(-ny * 0.65 + nz * 0.55, 0.0, 1.0)) + 0.07 * u.e.z;
        let bounce = (0.26 + 0.12 * u.e.w) * (0.55 + 0.45 * nz);
        var colour = albedo * (u.g.rgb * (u.e.x * diffuse) + u.h.rgb * fill + vec3<f32>(bounce));
        let rim = (1.0 - nz) * (1.0 - nz);
        colour += (u.g.rgb * 0.14 + u.h.rgb * 0.10) * (rim * (0.35 + 0.65 * u.e.y * (1.0 - 0.45 * u.e.w)));
        let cut = u.d.y * (1.0 - 0.35 * u.d.z);
        if (cut > 0.0 && u.o.w > 0.5) {
            let wx = f32(q.x + ox) + 0.5;
            let wy = f32(q.y + oy) + 0.5;
            if (u.m.w > 0.5 && u.m.z >= 0.85) {
                colour = cutEnd(colour, wx, wy, u.m, 0.0, cut, u.e.x, u.g.rgb, u.h.rgb, u.l.rgb);
            }
            if (u.n.w > 0.5 && u.n.z >= 0.85) {
                colour = cutEnd(colour, wx, wy, u.n, 1.3, cut, u.e.x, u.g.rgb, u.h.rgb, u.l.rgb);
            }
        }
        if (u.e.z > 0.0) {
            let grey = dot(colour, vec3<f32>(0.25, 0.65, 0.1));
            let cool = grey * vec3<f32>(0.48, 1.20, 0.82);
            colour = colour + (cool - colour) * (0.22 * u.e.z);
            colour = colour * (1.0 + 0.12 * u.e.z);
        }
        let aa = bc.x;
        outCol = vec4<f32>(colour * aa, aa) + outCol * (1.0 - aa);
    }
    return outCol;
}
"""

_BUD = """
struct U {
    a: vec4<f32>,
    b: vec4<f32>,
    c: vec4<f32>,
    d: vec4<f32>,
    e: vec4<f32>,
    f: vec4<f32>,
};
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tPrev: texture_2d<f32>;
@group(0) @binding(2) var<storage, read> buds: array<vec4<f32>>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    var col = textureLoad(tPrev, p, 0);
    let n = i32(u.a.z);
    for (var i = 0; i < n; i++) {
        let bud = buds[i];
        let bx0 = max(i32(bud.x - bud.z - 2.0), 0);
        let bx1 = min(i32(bud.x + bud.z + 3.0), i32(u.a.x));
        let by0 = max(i32(bud.y - bud.z - 2.0), 0);
        let by1 = min(i32(bud.y + bud.z + 3.0), i32(u.a.y));
        if (p.x >= bx0 && p.x < bx1 && p.y >= by0 && p.y < by1) {
            let xx = f32(p.x) + 0.5 - bud.x;
            let yy = f32(p.y) + 0.5 - bud.y;
            let rr = sqrt(xx * xx + yy * yy);
            let cov = clamp((bud.z - rr) + 0.5, 0.0, 1.0);
            let nz = sqrt(clamp(1.0 - (rr / bud.z) * (rr / bud.z), 0.0, 1.0));
            let nx = xx / bud.z;
            let ny = yy / bud.z;
            let ndl = nx * u.c.x + ny * u.c.y + nz * u.c.z;
            let diffuse = pow(clamp((ndl + 0.3) / 1.3, 0.0, 1.0), 1.3);
            let fill = (0.40 + 0.30 * u.b.z) * (0.70 + 0.35 * clamp(-ny * 0.6 + nz * 0.5, 0.0, 1.0)) + 0.08 * u.b.y;
            var c = u.f.rgb * (u.d.rgb * (u.b.x * diffuse) + u.e.rgb * fill);
            c += (u.d.rgb * 0.25 + u.e.rgb * 0.30) * (pow(clamp(ndl, 0.0, 1.0), 8.0) * 0.5);
            if (u.b.y > 0.0) {
                let grey = dot(c, vec3<f32>(0.25, 0.65, 0.1));
                c = c + (grey * vec3<f32>(0.48, 1.20, 0.82) - c) * (0.22 * u.b.y);
                c = c * (1.0 + 0.12 * u.b.y);
            }
            col = vec4<f32>(c * cov, cov) + col * (1.0 - cov);
        }
    }
    return col;
}
"""

_BSHIFT = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tSrc: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let size = vec2<i32>(i32(u.a.z), i32(u.a.w));
    let at = vec2<f32>(f32(p.x) - u.a.x, f32(p.y) - u.a.y);
    if (at.x < 0.0 || at.y < 0.0 || at.x > f32(size.x - 1) || at.y > f32(size.y - 1)) { return vec4<f32>(0.0); }
    let lo = vec2<i32>(floor(at));
    let hi = min(lo + vec2<i32>(1), size - vec2<i32>(1));
    let fr = at - vec2<f32>(lo);
    let a = textureLoad(tSrc, lo, 0).r;
    let b = textureLoad(tSrc, vec2<i32>(hi.x, lo.y), 0).r;
    let c = textureLoad(tSrc, vec2<i32>(lo.x, hi.y), 0).r;
    let d = textureLoad(tSrc, hi, 0).r;
    return vec4<f32>(mix(mix(a, b, fr.x), mix(c, d, fr.x), fr.y), 0.0, 0.0, 0.0);
}
"""

_LOW = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tPrev: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let k = i32(u.a.x);
    let base = vec2<i32>(fc.xy) * k;
    var acc = vec4<f32>(0.0);
    for (var j = 0; j < k; j++) {
        for (var i = 0; i < k; i++) {
            acc += textureLoad(tPrev, base + vec2<i32>(i, j), 0);
        }
    }
    return acc / f32(k * k);
}
"""

_SHIFT = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tSrc: texture_2d<f32>;
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let size = vec2<i32>(i32(u.a.x), i32(u.a.y));
    let at = vec2<f32>(f32(p.x) - u.a.z, f32(p.y) - u.a.w);
    if (at.x < 0.0 || at.y < 0.0 || at.x > f32(size.x - 1) || at.y > f32(size.y - 1)) { return vec4<f32>(0.0); }
    let lo = vec2<i32>(floor(at));
    let hi = min(lo + vec2<i32>(1), size - vec2<i32>(1));
    let fr = at - vec2<f32>(lo);
    let a = textureLoad(tSrc, lo, 0).a;
    let b = textureLoad(tSrc, vec2<i32>(hi.x, lo.y), 0).a;
    let c = textureLoad(tSrc, vec2<i32>(lo.x, hi.y), 0).a;
    let d = textureLoad(tSrc, hi, 0).a;
    return vec4<f32>(mix(mix(a, b, fr.x), mix(c, d, fr.x), fr.y), 0.0, 0.0, 0.0);
}
"""

_FINAL = """
struct U { a: vec4<f32> };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var tLow: texture_2d<f32>;
@group(0) @binding(2) var tCast: texture_2d<f32>;
@group(0) @binding(3) var tTouch: texture_2d<f32>;
fn srgb1(v: f32) -> f32 {
    let c = clamp(v, 0.0, 1.0);
    return select(c * 12.92, 1.055 * pow(c, 1.0 / 2.4) - 0.055, c > 0.0031308);
}
@fragment fn fs(@builtin(position) fc: vec4<f32>) -> @location(0) vec4<f32> {
    let p = vec2<i32>(fc.xy);
    let low = textureLoad(tLow, p, 0) * u.a.x;
    let castV = 0.30 * textureLoad(tCast, p, 0).r;
    let touchV = 0.15 * textureLoad(tTouch, p, 0).r;
    let s = 1.0 - (1.0 - castV) * (1.0 - touchV);
    let a = low.a + s * (1.0 - low.a);
    let rgb0 = low.rgb / max(a, 1e-5);
    let hi = vec3<f32>(0.6) + 0.4 * tanh((rgb0 - vec3<f32>(0.6)) / 0.4);
    let rgb = select(hi, rgb0, rgb0 <= vec3<f32>(0.6));
    let outrgb = vec3<f32>(srgb1(rgb.r), srgb1(rgb.g), srgb1(rgb.b)) * a;
    return vec4<f32>(outrgb, a);
}
"""

_BUD_LINEAR = wood._linear(wood._BUD)

for _name, _source in [('woodmat', _MAT), ('woodrsta', _RSTA), ('woodrstb', _RSTB), ('woodcomp', _COMP),
                       ('woodbud', _BUD), ('woodbshift', _BSHIFT), ('woodlow', _LOW), ('woodshift', _SHIFT), ('woodfinal', _FINAL)]:
	gpu._PROGRAMS[_name] = _source


def _segments(P, radii, x0, y0):
	"""The stick's capsules packed for the raster shaders (two vec4 per segment, in the stick's box)."""
	seg = P[1:] - P[:-1]
	seg_len = np.hypot(seg[:, 0], seg[:, 1])
	s0 = np.concatenate(([0.0], np.cumsum(seg_len)))
	out = np.zeros((2 * len(seg), 4), np.float32)
	for i in range(len(seg)):
		dx, dy = float(seg[i, 0]), float(seg[i, 1])
		ln = max(float(seg_len[i]), 1e-6)
		out[2 * i] = (float(P[i, 0]) - x0, float(P[i, 1]) - y0, dx, dy)
		out[2 * i + 1] = (ln, float(radii[i]), float(radii[i + 1]), float(s0[i]))
	return out


def _prune(engine, count: int) -> None:
	"""Drop the per-stick targets of an earlier, busier picture so the cache follows the current one."""
	for key in [key for key in engine.targets if (match := _STICK_TARGET.match(key[0])) and int(match.group(1)) >= count]:
		del engine.targets[key]


def _render(engine, canvas, build, bundle, thick, bend, bark, knots, twigs, buds, tint, warm, cut):
	p = _prepare(canvas, build, bundle, thick, bend, bark, knots, twigs, buds, tint, warm, cut)
	height, width, k, S = p['height'], p['width'], p['k'], p['S']
	params, palette, tintf = p['params'], p['palette'], p['tintf']
	toward, key_l, sky = params['toward'], params['key'], params['sky']
	shadow_dir = params['shadow_dir']
	_prune(engine, len(p['sticks']) + len(p['twigs']))
	enc = engine.begin()

	tx_inside = engine.upload('wood~inside', p['inside'])
	tx_soft = engine.upload('wood~soft', p['soft_inside'])

	# --- the bed under the sticks
	ping = engine.target('wood~pic0', width, height)
	pong = engine.target('wood~pic1', width, height)
	w0 = _waves_array(p['mat_waves'][0])
	w1 = _waves_array(p['mat_waves'][1])
	engine.draw(enc, 'woodmat', ping, textures=(tx_inside, tx_soft), uniform=gpu._u(
		width, height, S, 1.0 if p['twigs_style'] else 0.0,
		params['bark'], len(w0) // 4, len(w1) // 4, 0.0,
		*palette[0], 0.0, *palette[1], 0.0, *palette[2], 0.0,
		*key_l, 0.0, *sky, 0.0),
		storage=(engine.storage(w0), engine.storage(w1)))

	# --- the sticks, then the twigs, each clipped to its box and laid over the picture in order
	order = [(spec, True) for spec in p['sticks']] + [(spec, False) for spec in p['twigs']]
	for index, (spec, outlined) in enumerate(order):
		P, radii = spec['P'], spec['radii']
		reach = float(radii.max()) + 2.0
		x0 = int(max(np.floor(P[:, 0].min() - reach), 0))
		x1 = int(min(np.ceil(P[:, 0].max() + reach), width))
		y0 = int(max(np.floor(P[:, 1].min() - reach), 0))
		y1 = int(min(np.ceil(P[:, 1].max() + reach), height))
		bw, bh = x1 - x0, y1 - y0
		if bw < 1 or bh < 1:
			continue
		segs = _segments(P, radii, x0, y0)
		buf = engine.storage(segs)
		A = engine.target(f'wood~ra{index}', bw, bh)
		B = engine.target(f'wood~rb{index}', bw, bh)
		engine.draw(enc, 'woodrsta', A, uniform=gpu._u(segs.shape[0] // 2, 0.0, 0.0, 0.0), storage=(buf,))
		engine.draw(enc, 'woodrstb', B, uniform=gpu._u(segs.shape[0] // 2, x0, y0, S, 1.0 if outlined else 0.0, width, height, 0.0),
			textures=(tx_inside,), storage=(buf,))
		r_spec = float(spec['R'])
		sh0 = engine.target(f'wood~shs{index}', bw, bh)
		engine.draw(enc, 'woodbshift', sh0, textures=(B,),
			uniform=gpu._u(float(shadow_dir[0] * 0.58 * r_spec), float(shadow_dir[1] * 0.58 * r_spec), bw, bh))
		sh = engine.blur(enc, sh0, f'wood~sh{index}', max(0.36 * r_spec, 0.8))

		knot_list = spec['knots']
		knots_arr = np.array([kn[:4] for kn in knot_list], np.float32).reshape(-1, 4) if knot_list else np.zeros((1, 4), np.float32)
		knot_str = np.array([kn[4] for kn in knot_list], np.float32) if knot_list else np.zeros(1, np.float32)
		grain = _waves_array(spec['grain'])
		furrow = _waves_array(spec['furrow'])
		P0, P1 = spec['P'][0], spec['P'][-1]
		r0, r1 = float(spec['radii'][0]), float(spec['radii'][-1])
		free0, free1 = (1.0 if spec['free'][0] else 0.0), (1.0 if spec['free'][1] else 0.0)
		any_free = 1.0 if any(spec['free']) else 0.0
		engine.draw(enc, 'woodcomp', pong, uniform=gpu._u(
			width, height, x0, y0,
			bw, bh, float(shadow_dir[0] * 0.58 * r_spec), float(shadow_dir[1] * 0.58 * r_spec),
			r_spec, spec['rank'], spec['tone'], spec['value'],
			params['bark'], params['cut'], params['soft'], 0.27 * (1.0 - 0.6 * params['soft']),
			params['strength'], params['level'], params['night'], params['overcast'],
			*toward, 1.0 if outlined else 0.0,
			*key_l, 0.0, *sky, 0.0, *tintf, 0.0,
			*palette[0], 0.0, *palette[1], 0.0, *palette[2], 0.0,
			float(P0[0]), float(P0[1]), r0, free0,
			float(P1[0]), float(P1[1]), r1, free1,
			float(len(knot_list)), float(len(grain) // 4), float(len(furrow) // 4), any_free),
			textures=(ping, A, B, sh),
			storage=(engine.storage(grain), engine.storage(furrow), engine.storage(knots_arr), engine.storage(knot_str)))
		ping, pong = pong, ping

	# --- the buds, in the order they were made
	if p['buds']:
		bud_arr = np.array([(x, y, r, 0.0) for x, y, r in p['buds']], np.float32).reshape(-1, 4)
		bud_out = engine.target('wood~buds', width, height)
		engine.draw(enc, 'woodbud', bud_out, textures=(ping,), uniform=gpu._u(
			width, height, len(p['buds']), 0.0,
			params['strength'], params['night'], params['overcast'], 0.0,
			*toward, 0.0, *key_l, 0.0, *sky, 0.0, *_BUD_LINEAR, 0.0),
			storage=(engine.storage(bud_arr),))
		ping = bud_out

	# --- average the supersamples down, then the shadow the whole picture throws on the card
	cw, ch = canvas.shape[1], canvas.shape[0]
	px0 = float(canvas.px)
	low = engine.target('wood~low', cw, ch)
	engine.draw(enc, 'woodlow', low, textures=(ping,), uniform=gpu._u(k, 0.0, 0.0, 0.0))
	s1 = engine.target('wood~s1', cw, ch)
	engine.draw(enc, 'woodshift', s1, textures=(low,), uniform=gpu._u(cw, ch, float(shadow_dir[0] * 0.014 * px0), 0.030 * px0))
	cast = engine.blur(enc, s1, 'wood~cast', 0.017 * px0)
	s2 = engine.target('wood~s2', cw, ch)
	engine.draw(enc, 'woodshift', s2, textures=(low,), uniform=gpu._u(cw, ch, 0.0, 0.006 * px0))
	touch = engine.blur(enc, s2, 'wood~touch', 0.006 * px0)
	out = engine.target('wood~out', cw, ch, 'rgba8unorm')
	engine.draw(enc, 'woodfinal', out, textures=(low, cast, touch), uniform=gpu._u(1.0))
	raw = engine.read8(enc, out)
	return raw.astype(np.float32) / 255.0


def render_gpu(canvas, build='solid', bundle=3, thick=0.8, bend=0.25, bark=0.7, knots=0.5, twigs=0.4, buds=0.0, tint=0.25, warm=0.5, cut=0.6) -> np.ndarray:
	"""`wood.render` on the GPU (same result, premultiplied RGBA float H x W x 4); needs an adapter."""
	engine = gpu.engine()
	if engine is None:
		raise RuntimeError('no wgpu adapter')
	with engine.lock:
		return _render(engine, canvas, build, bundle, thick, bend, bark, knots, twigs, buds, tint, warm, cut)
