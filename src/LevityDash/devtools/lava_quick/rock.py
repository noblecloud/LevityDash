#!/usr/bin/env python
"""One block of stone per number, from the first glow in its cracks (86 °F) to the last chips frozen into clear ice (14 °F).

Each digit is cut out of a slab: a signed field in 3D, `max(outline(x, y), |z| - T/2)`, T about 0.32 units deep
(deeper than the ~0.2 wide strokes). Blocks and breaks are the *minimum* of scattered tilted planes (struck stone
has convex ridges, not the pavers a per-cell Voronoi height gives), with a penalty away from each site's nearest
neighbour, clamped, and only a little fine grain on top. Chips sit along the front edge.

The cracks do all the work. They are the same ones at every temperature (`weathering` says how far each thing has gone):
hot, the melt inside shines through them; mild, they are hairlines; chilly, water seeps out of them and runs down;
below freezing that water is ice, grows out over the stone and pries the pieces apart until they drift, ever smaller, in the ice.

The view is nearly parallel and fixed: the front keeps the digit's normal place and size, the sides trail away, so
the bake traces the block once and stores what each pixel sees:

    rock.png   upper: normal x, normal y, occlusion      lower: albedo tone, depth, coverage
    seams.png  upper: distance to the crack, running water, film of water      lower: sunlight, how far the ice has come, unevenness
    shape.png  coverage as a mask (green 0 inside), for the baker's ink span (below freezing: the ice's own)

`rock.frag` only lights those pictures: warm key from the upper left, cool sky fill, almost no specular when dry.
"""
from __future__ import annotations

import time

import numpy as np
from scipy import ndimage as nd
from scipy.spatial import cKDTree

import bake

S = 400                                  # samples per unit of the baked pictures
H, W = round(bake.FIELD[1] * S), round(bake.FIELD[0] * S)       # 680 x 1000
TRACE = 1                                # the trace runs at 1/TRACE this size, the pictures are interpolated up
T_CENTRE = np.array([1.25, 0.85, 0.0])   # the middle of the digit box
CAMERA = (-1.0, 1.75, 6.0)               # offset of the eye from the box centre: from below, nearly parallel
T = 0.32                                 # block thickness, in units
TILT = 0.11                              # how far the sites' planes tilt
DEPTH_MAX = 0.42                         # the depth channel's full scale, in units
R = 64                                   # samples per unit of the coarse volume the points are traced in
NORMAL_AXES = (('wght', 900), ('ROND', 0), ('opsz', 14))
SEED = 3
SUN = np.array([-0.52, -0.62, 0.59]) / np.linalg.norm([0.52, 0.62, 0.59])       # toward the light, as `Rock.qml` has it, with y down
APART = 0.30                             # how far the cracks are from each other
SEAM = 0.16                              # the crack distance channel's full scale, in units (it is stored as a square root)


def _ss(a, b, x):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def weathering(celsius: float) -> dict:
    """How far each thing has gone at a temperature, 0..1, and the outline the block is cut to."""
    f = celsius * 1.8 + 32
    ease = lambda a, b: float(_ss(0, 1, (f - a) / (b - a)))
    hot, cold = ease(63, 87), ease(56, 32)
    return {
        'hot': hot,                      # how much the melt inside shines
        'wet': ease(58, 41),             # how far the water has soaked out of the cracks
        'flow': ease(53, 37),            # how much runs down
        'ice': ease(35.5, 19),           # how far the ice has come
        'turn': ease(50, 31),            # how far it has turned to be seen the way the ice is
        'split': ease(34, 13),           # how far it has pried the pieces apart
        'axes': (('wght', round(900 - 200 * cold)), ('ROND', round(12 * cold + 46 * ease(66, 87))), ('opsz', 14)),
    }


def _unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-9)


def _noise3(p, freq, grid):
    return nd.map_coordinates(grid, p.T.astype(np.float32) * freq, order=1, mode='grid-wrap')


class Carved:
    """One block of stone cut to one number, in its own 3D space (x right, y down, z out of the screen; the front face is z = 0)."""

    def __init__(self, text, axes=None, path=None, seed=SEED, state=None):
        self.seed = seed
        self.state = {'hot': 0.0, 'wet': 0.0, 'flow': 0.0, 'ice': 0.0, 'split': 0.0, **(state or {})}
        turn = self.state.get('turn', 0.0)                      # the ice is seen straight from below and is not as deep, so the stone comes round to that before it is inside
        self.T = T + (0.19 - T) * turn
        self.cam = T_CENTRE + np.array(CAMERA) * (1 - turn, 1, 1)
        f, _ = bake.outline(text, True, axes or NORMAL_AXES, path or bake.FONT, 0.0)
        self.field = nd.gaussian_filter(nd.zoom(f, (H / f.shape[0], W / f.shape[1]), order=1), 1.5).astype(np.float32)
        G = 64
        self.g3 = []
        for i in (1, 2):
            a = nd.gaussian_filter(np.random.default_rng(i).standard_normal((G,) * 3), 1.1, mode='wrap')
            self.g3.append((a / a.std()).astype(np.float32))
        self.sites, self.off, self.tilts, self.tree = self._sites()
        self._cracks()
        self._volume()

    # -- the solid -------------------------------------------------------------------------------------------------

    def _base(self, p):
        a = nd.map_coordinates(self.field, [p[:, 1] * S, p[:, 0] * S], order=1, mode='nearest')
        b = np.abs(p[:, 2] + self.T / 2) - self.T / 2
        k = 0.006
        edge = np.exp(-((np.abs(a) + np.abs(b)) / 0.035) ** 2)
        return np.maximum(a, b) + np.maximum(k - np.abs(a - b), 0) ** 2 / (4 * k) + edge * (0.004 + 0.030 * np.clip(_noise3(p, 11, self.g3[1]) - 0.5, 0, 1.5))

    def _sites(self):
        rng = np.random.default_rng(self.seed)
        cell = 0.15
        n = int(2.7 * 1.9 * (T + 0.2) / cell ** 3)
        s = rng.uniform((-0.1, -0.1, -T - 0.1), (2.6, 1.8, 0.1), (n, 3))
        off = rng.uniform(-0.010, 0.010, n) * TILT / 0.11
        tilt = rng.normal(0, TILT, (n, 3))
        return s, off, tilt, cKDTree(s)

    def _cracks(self):
        """The pieces the block breaks into: seeds in the plane, the same for every number, and where frost has moved each to."""
        rng = np.random.default_rng(self.seed + 40)
        rows, cols = int(1.9 / APART / 0.9) + 2, int(2.8 / APART) + 2
        i, j = np.mgrid[0:rows, 0:cols]
        x = (j + 0.5 * (i % 2)) * APART + rng.uniform(-0.36, 0.36, i.shape) * APART - 0.2
        y = i * APART * 0.9 + rng.uniform(-0.36, 0.36, i.shape) * APART - 0.1
        self.pieces = np.stack([x.ravel(), y.ravel()], -1)
        self.piecetree = cKDTree(self.pieces)
        self.around = self.piecetree.query(self.pieces, k=9)[1][:, 1:]
        n, split = len(self.pieces), self.state['split']
        self.moved = rng.uniform(-1, 1, (n, 3)) * np.array([0.022, 0.022, 0.05]) * split - np.array([0, 0, 0.05]) * split
        self.turned = rng.uniform(-0.30, 0.30, n) * split
        self.leant = rng.uniform(-0.45, 0.45, (n, 2)) * split
        self.gap = 0.034 * split ** 1.2      # half as wide as the gap between two pieces
        self.worn = 0.034 * split ** 1.5      # how much has gone from their outside

    def crooked(self, p):
        """Where `p` is on the plane of the pieces: cracks are not straight, nor do they go straight back."""
        return p[:, :2] + self._bend(p)

    def _bend(self, p):
        g = self.g3
        return np.stack([0.030 * _noise3(p, 7, g[0]) + 0.007 * _noise3(p, 34, g[1]) + 0.10 * p[:, 2] * _noise3(p, 3, g[1]),
                         0.030 * _noise3(p + 0.37, 7, g[1]) + 0.007 * _noise3(p + 0.37, 34, g[0]) + 0.10 * p[:, 2] * _noise3(p + 0.6, 3, g[0])], -1)

    def seam(self, q, i):
        """How far `q` is inside piece `i`: the distance to the nearest crack."""
        s = self.pieces[i]
        far = np.full(len(q), 9.0)
        own = ((q - s) ** 2).sum(-1)
        for k in range(self.around.shape[1]):
            other = self.pieces[self.around[i, k]]
            far = np.minimum(far, (((q - other) ** 2).sum(-1) - own) / (2 * np.linalg.norm(other - s, axis=-1)))
        return far

    def part(self, p, known=None):
        """Which piece is at `p`: its number, `p` in the block before it broke, the broken block's coarse field, and the distance to the crack."""
        if self.state['split'] <= 0:
            if known is None or 'piece' not in known:
                bend = self._bend(p)
                i = self.piecetree.query(p[:, :2] + bend, workers=-1)[1]
                if known is not None:
                    known['piece'], known['bend'] = i, bend
            else:
                i, bend = known['piece'], known['bend']
            q = p[:, :2] + bend
            return i, p, self._base(p), self.seam(q, i)
        if known is None or 'near' not in known:
            near, bends = self.piecetree.query(self.crooked(p), k=3, workers=-1)[1], {}
            if known is not None:
                known['near'], known['bends'] = near, bends
        else:
            near, bends = known['near'], known['bends']
        best = None
        for k in range(3):
            i = near[:, k]
            at = np.concatenate([self.pieces[i], np.full((len(p), 1), -self.T / 2)], -1)
            v = p - at - self.moved[i]
            c, s = np.cos(self.turned[i]), np.sin(self.turned[i])
            v = np.stack([c * v[:, 0] + s * v[:, 1], c * v[:, 1] - s * v[:, 0], v[:, 2] + self.leant[i, 0] * v[:, 0] + self.leant[i, 1] * v[:, 1]], -1)
            q = at + v
            if k not in bends:
                bends[k] = self._bend(q)
            far = self.seam(q[:, :2] + bends[k], i)
            a, b = self._base(q) + self.worn, self.gap - far
            solid = np.maximum(a, b) + np.maximum(0.03 - np.abs(a - b), 0) ** 2 / 0.12
            if best is None:
                best = [i, q, solid, far]
            else:
                take = solid < best[2]
                best = [np.where(take, i, best[0]), np.where(take[:, None], q, best[1]), np.where(take, solid, best[2]), np.where(take, far, best[3])]
        return best

    def stone(self, p, fine=True, more=False, known=None):
        """The rock's signed field: the rounded slab in its pieces, the minimum of the nearby tilted planes, the cracks, and fine grain. `known` is
        a dict that keeps what hardly changes from call to call when the same points only move a little."""
        i, q, solid, far = self.part(p, known)
        k = None if known is None else known.get('sites')
        if k is None:
            k = self.tree.query(q, k=10, workers=-1)[1]
            if known is not None:
                known['sites'] = k
        v = q[:, None] - self.sites[k]
        d = np.sqrt((v * v).sum(-1))
        h = (self.off[k] + (self.tilts[k] * v).sum(-1) - 1.2 * np.maximum(d - d.min(1, keepdims=True) - 0.03, 0)).max(1)
        h = np.clip(h, -0.005, 0.034)
        r = solid + h + 0.004
        if fine:
            wide = 0.005 + 0.012 * self.state['hot'] + 0.004 * self.state['wet']
            r = r + (0.010 + 0.010 * self.state['hot']) * np.clip(1 - far / wide, 0, 1) ** 1.5 * (1 - self.state['split'])
            r = r + 0.0016 * _noise3(q, 30, self.g3[0]) + 0.0011 * _noise3(q, 75, self.g3[1]) + 0.0009 * _noise3(q, 170, self.g3[0])
        return (r, i, q, far) if more else r

    def _volume(self):
        """The coarse signed volume the rays march through; exact field near the surface."""
        vx, vy, vz = (np.arange(a, b, 1 / R) for a, b in ((-0.05, 2.55), (-0.05, 1.75), (-self.T - 0.08, 0.08)))
        self.origin = np.array([vx[0], vy[0], vz[0]])
        P = np.stack(np.meshgrid(vx, vy, vz, indexing='ij'), -1).reshape(-1, 3)
        bb = self._base(P)
        vol = bb + self.worn
        near = np.abs(bb) < (0.12 if self.state['split'] <= 0 else 0.20)
        if self.state['split'] > 0:
            near |= bb < 0
        vol[near] = self.stone(P[near], False)
        self.volume = vol.reshape(len(vx), len(vy), len(vz)).astype(np.float32)

    def depth(self, p):
        return nd.map_coordinates(self.volume, ((p - self.origin) * R).T, order=1, mode='nearest')

    # -- tracing and shading ---------------------------------------------------------------------------------------

    def trace(self):
        """Sphere-trace the block once from the fixed eye; returns what every pixel sees."""
        th, tw = H // TRACE, W // TRACE
        ss = S / TRACE
        Y, X = np.mgrid[0:th, 0:tw] / ss
        P0 = np.stack([X.ravel(), Y.ravel(), np.zeros(th * tw)], -1)
        ray = P0 - self.cam
        ray /= np.linalg.norm(ray, axis=1, keepdims=True)
        t = -0.07 / np.abs(ray[:, 2])
        live, hit = np.ones(th * tw, bool), np.zeros(th * tw, bool)
        for _ in range(120):
            j = np.nonzero(live)[0]
            if not len(j):
                break
            p = P0[j] + ray[j] * t[j, None]
            d = self.depth(p)
            struck = d < 0.0015
            hit[j[struck]] = True
            live[j[struck | (p[:, 2] < -self.T - 0.06)]] = False
            t[j] += np.where(struck, 0, np.maximum(d * 0.65, 0.0015))
        j = np.nonzero(hit)[0]
        p = P0[j] + ray[j] * t[j, None]
        known = {}
        for _ in range(3):
            p = p + ray[j] * np.clip(self.stone(p, known=known) * 0.7, -0.01, 0.01)[:, None]
        e = 0.0022
        corners = np.array([[1, -1, -1], [-1, -1, 1], [-1, 1, -1], [1, 1, 1.0]])
        N = sum(q * self.stone(p + q * e, known=known)[:, None] for q in corners)
        N = _unit(N)
        return j, p, ray[j], N, th, tw

    def _water(self, block, far, up, uneven):
        """What comes out of the cracks, seen from the front: running water (its height, also where a drop hangs below the block), the film it
        leaves, and how far the ice has grown, all 0..1 at the size of the pictures."""
        wet, flow, ice = self.state['wet'], self.state['flow'], self.state['ice']
        rng = np.random.default_rng(self.seed + 41)
        h, w = block.shape
        run = np.zeros((h, w), np.float32)
        nearrun = np.full((h, w), 9.0, np.float32)
        if flow > 0:
            y, x = np.nonzero(block & (far < 0.005))
            many = 90
            if len(y):
                pick = rng.integers(0, len(y), many)
                turn = nd.gaussian_filter(np.random.default_rng(self.seed).standard_normal((h // 8 + 2, w // 8 + 2)), 2.2)
                turn /= turn.std()
                begun = []
                line, thick = np.zeros((h, w), bool), np.zeros((h, w), np.float32)
                for n, (sy, sx) in enumerate(zip(y[pick], x[pick])):
                    wide = rng.uniform(0.0050, 0.0130)
                    luck, long = n / many, rng.uniform(0.12, 0.60)
                    if luck > 0.75 * flow or any(abs(sx - bx) < 0.022 * S and abs(sy - by) < 0.25 * S for bx, by in begun):
                        continue
                    begun.append((sx, sy))
                    long *= min(1.0, 0.25 + 1.6 * (flow - luck))
                    fy, fx, gone, out = float(sy), float(sx), 0.0, 0.0
                    while gone < long and out < 0.022:
                        iy, ix = int(fy), int(fx)
                        if not (0 <= iy < h - 2 and 2 <= ix < w - 2):
                            break
                        inside = block[iy, ix]
                        if not inside and out == 0 and block[min(iy + int(0.03 * S), h - 1), ix]:
                            break                                     # a notch: it falls clear
                        line[iy, ix] = True
                        bead = 1 + 0.9 * np.exp(-((long - gone) / 0.016) ** 2) + 26 * out
                        thick[iy, ix] = max(thick[iy, ix], wide * bead * (0.85 + 0.3 * np.sin(gone * 90 + n)))
                        out += 0 if inside else 1 / S
                        gone += 1 / S
                        fy += 1.0
                        fx += 0.24 * turn[iy // 8, ix // 8] * (1 if inside else 0)
                if line.any():
                    away, at = nd.distance_transform_edt(~line, return_indices=True)
                    r = thick[at[0], at[1]]
                    run = np.sqrt(np.clip(1 - (away / S / np.maximum(r, 1e-4)) ** 2, 0, 1)).astype(np.float32)
                    nearrun = (away / S).astype(np.float32)
        rough = 0.030 * (uneven - 0.5) / 0.2
        source = np.minimum(far, nearrun * 1.4)
        film = _ss(0.020, -0.012, source + rough * 0.7 - 0.20 * wet ** 1.3 + 0.02) if wet > 0 else np.zeros((h, w))
        ledge = nd.gaussian_filter(block.astype(np.float32), 0.02 * S)
        reach = np.minimum(far, nearrun * 0.8) + rough + 0.05 * (up - 0.5) * 2 - 0.03 * (1 - ledge)
        frozen = _ss(0.012, -0.012, reach - 0.27 * ice ** 0.9 + 0.055) if ice > 0 else np.zeros((h, w))
        if ice > 0:
            seen = nd.gaussian_filter(block.astype(np.float32), 2.0) > 0.5
            # past the outline it is as far as the stone near by, more and more smoothly
            beyond, away = np.zeros((h, w)), nd.distance_transform_edt(~seen) / S
            for wide, start in ((0.015, 0.0), (0.05, 0.02), (0.16, 0.08)):
                part = bake._blur(np.where(seen, frozen, 0).astype(np.float32), wide * S) / np.maximum(bake._blur(seen.astype(np.float32), wide * S), 1e-4)
                beyond = beyond + (part - beyond) * _ss(start - 0.01, start + 0.03, away)
            frozen = nd.gaussian_filter(np.where(seen, frozen, beyond), 1.0)
        return run, np.clip(film, 0, 1), np.clip(frozen, 0, 1)

    def pictures(self, times=None):
        from PySide6.QtGui import QImage
        times = {} if times is None else times
        start = time.perf_counter()

        def lap(name):
            nonlocal start
            times[name], start = round((time.perf_counter() - start) * 1000), time.perf_counter()

        lap('volume')
        j, p, ray, N, th, tw = self.trace()
        lap('trace')
        n = th * tw
        # Orientation: the picture is x right, y down; store the normal's y up (what the shader lights with).
        def stack(values, fill=0.0):
            a = np.full(n, fill, np.float32)
            a[j] = values
            return a.reshape(th, tw)

        nx, ny, nz = stack(N[:, 0]), stack(-N[:, 1]), stack(N[:, 2])
        # occlusion from horizons: how much of the sky the surrounding stone takes away
        o = np.ones(len(p))
        for a, wgt in ((0.012, 0.9), (0.03, 0.75), (0.07, 0.6), (0.13, 0.4)):
            o -= wgt * np.clip(a - self.depth(p + N * a), 0, a) / a * 0.55
        occ = np.clip(o, 0.12, 1)
        _, piece, q, far = self.stone(p, more=True)
        tone = np.clip(0.5 + 0.17 * _noise3(q, 9, self.g3[0]) + 0.10 * _noise3(q, 28, self.g3[1]) + 0.06 * (_noise3(q, 60, self.g3[0]) - 0.5), 0, 1)
        tone *= 1 - 0.30 * _ss(0.9, 2.0, _noise3(q, 150, self.g3[1]))
        sun = np.ones(len(p))
        start_ = p + N * 0.007
        for along in np.geomspace(0.012, 0.36, 15):
            sun = np.minimum(sun, np.clip(0.5 + self.depth(start_ + SUN * along) / (0.004 + 0.07 * along), 0, 1))
        lap('light')
        depth = np.clip((p[:, 2] + DEPTH_MAX) / DEPTH_MAX, 0, 1)

        occ, tone, depth, sun = stack(occ), stack(tone), stack(depth), stack(sun)
        seam = stack(np.sqrt(np.clip(far / SEAM, 0, 1)), 1.0)
        uneven = stack(np.clip(0.5 + 0.22 * _noise3(q, 13, self.g3[1]) + 0.10 * _noise3(q, 40, self.g3[0]), 0, 1))

        def fill(a, hit):
            """Smoothly extend the colour under the silhouette so sampling up close does not go dark."""
            w = nd.gaussian_filter(hit.astype(np.float32), 1.4)
            return nd.gaussian_filter(a * hit, 1.4) / np.maximum(w, 1e-4)

        hit = np.zeros(n, np.float32)
        hit[j] = 1.0
        hit = hit.reshape(th, tw)
        cov = hit.copy()
        nx, ny, nz, occ, tone, depth, sun, seam, uneven = (fill(a, hit) for a in (nx, ny, nz, occ, tone, depth, sun, seam, uneven))
        run, film, ice = self._water(hit > 0.5, seam ** 2 * SEAM, ny, uneven)
        lap('water')
        # upsample to the picture size
        zoom = lambda a: nd.zoom(a, (H / th, W / tw), order=1, mode='nearest').astype(np.float32)
        nx, ny, nz, occ, tone, depth, cov = (zoom(a) for a in (nx, ny, nz, occ, tone, depth, cov))
        nx, ny, nz, cov = (np.clip(a, -1, 1) for a in (nx, ny, nz, cov))
        nx, ny, nz = _unit(np.stack([nx, ny, nz], -1)).transpose(2, 0, 1)
        nx = np.clip(nx * 0.5 + 0.5, 0, 1)
        ny = np.clip(ny * 0.5 + 0.5, 0, 1)
        occ, tone, depth, cov = (np.clip(a, 0, 1) for a in (occ, tone, depth, cov))

        def picture(upper, lower):
            data = np.concatenate([np.stack(upper, -1), np.stack(lower, -1)])
            data = np.ascontiguousarray((np.clip(data, 0, 1) * 255 + 0.5).astype(np.uint8))
            return QImage(data.data, data.shape[1], data.shape[0], data.shape[1] * 3, QImage.Format.Format_RGB888).copy()

        rock = picture((nx, ny, occ), (tone, depth, cov))
        seams = picture((seam, run, film), (sun, ice, uneven))
        # a shape mask like `bake.py`'s (green < 127 inside) so `bakery.across` finds the digit span
        inside = np.clip(1 - cov * 3, 0, 1)
        mask = np.stack([inside, inside, inside], -1)
        mask = np.ascontiguousarray((np.clip(mask, 0, 1) * 255 + 0.5).astype(np.uint8))
        shape = QImage(mask.data, mask.shape[1], mask.shape[0], mask.shape[1] * 3, QImage.Format.Format_RGB888).copy()
        lap('pictures')
        return {'rock': rock, 'seams': seams, 'shape': shape}


def rockpictures(text: str, celsius: float = 17.0, axes=None, path=None, seed=SEED, times: dict = None, felt: float = None) -> dict:
    """Every picture one number needs between lava and clear ice: the block, its cracks and water, its ink mask, and below freezing the ice round it.
    `felt` is the temperature the stone goes by, when the label has its own `lava-from` or `ice-until`."""
    times = {} if times is None else times
    start = time.perf_counter()
    state = weathering(celsius if felt is None else felt)
    out = Carved(text, axes=axes or state['axes'], path=path, seed=seed, state=state).pictures(times)
    times['carve'] = round((time.perf_counter() - start) * 1000)
    if state['ice'] > 0:
        from freeze import freeze, weather
        out |= freeze(text, axes, path or bake.FONT, **weather(celsius)[0])
        times['ice'] = round((time.perf_counter() - start) * 1000) - times['carve']
    return out


if __name__ == '__main__':
    import sys
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    text = sys.argv[1] if len(sys.argv) > 1 else '62°'
    out = sys.argv[2] if len(sys.argv) > 2 else '.'
    times = {}
    for name, picture in rockpictures(text, (float(text.strip('°')) - 32) / 1.8, times=times).items():
        picture.save(f'{out}/{name}.png')
    print(text, times)
