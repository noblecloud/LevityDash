#!/usr/bin/env python
"""The dry stone number as a carved solid block, traced once and baked into pictures for `shaders/rock.frag`.

Each digit is cut out of a slab: a signed field in 3D, `max(outline(x, y), |z| - T/2)`, T about 0.32 units deep
(deeper than the ~0.2 wide strokes). Blocks and breaks are the *minimum* of scattered tilted planes (struck stone
has convex ridges, not the pavers a per-cell Voronoi height gives), with a penalty away from each site's nearest
neighbour, clamped, and only a little fine grain on top. Chips sit along the front edge.

The view is nearly parallel and fixed: the front keeps the digit's normal place and size, the sides trail away, so
the bake traces the block once and stores what each pixel sees:

    rock.png   upper: normal x, normal y, occlusion      lower: albedo tone, depth, coverage
    shape.png  coverage as a mask (green 0 inside), for the baker's ink span

`rock.frag` only lights those pictures: warm key from the upper left with a shadow marched over the depth
picture, cool sky fill, almost no specular when dry.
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


def _ss(a, b, x):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def _unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-9)


def _noise3(p, freq, grid):
    g = grid.shape[0]
    return nd.map_coordinates(grid, tuple((p[:, i] * freq) % g for i in range(3)), order=1, mode='grid-wrap')


class Carved:
    """One block of stone cut to one number, in its own 3D space (x right, y down, z out of the screen; the front face is z = 0)."""

    def __init__(self, text, axes=None, path=None, seed=SEED):
        self.seed = seed
        self.cam = T_CENTRE + np.array(CAMERA)
        f, _ = bake.outline(text, True, axes or NORMAL_AXES, path or bake.FONT, 0.0)
        self.field = nd.gaussian_filter(nd.zoom(f, (H / f.shape[0], W / f.shape[1]), order=1), 1.5).astype(np.float32)
        G = 64
        self.g3 = []
        for i in (1, 2):
            a = nd.gaussian_filter(np.random.default_rng(i).standard_normal((G,) * 3), 1.1, mode='wrap')
            self.g3.append((a / a.std()).astype(np.float32))
        self.sites, self.off, self.tilts, self.tree = self._sites()
        self._volume()

    # -- the solid -------------------------------------------------------------------------------------------------

    def _base(self, p):
        a = nd.map_coordinates(self.field, [p[:, 1] * S, p[:, 0] * S], order=1, mode='nearest')
        b = np.abs(p[:, 2] + T / 2) - T / 2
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

    def stone(self, p, fine=True):
        """The bare rock's signed field: the rounded slab, the minimum of the nearby tilted planes, and fine grain."""
        d, k = self.tree.query(p, k=10, workers=-1)
        q = p[:, None] - self.sites[k]
        h = (self.off[k] + (self.tilts[k] * q).sum(-1) - 1.2 * np.maximum(d - d[:, :1] - 0.03, 0)).max(1)
        h = np.clip(h, -0.005, 0.034)
        r = self._base(p) + h + 0.004
        if fine:
            r = r + 0.0016 * _noise3(p, 30, self.g3[0]) + 0.0011 * _noise3(p, 75, self.g3[1]) + 0.0009 * _noise3(p, 170, self.g3[0])
        return r

    def _volume(self):
        """The coarse signed volume the rays march through; exact field near the surface."""
        vx, vy, vz = (np.arange(a, b, 1 / R) for a, b in ((-0.05, 2.55), (-0.05, 1.75), (-T - 0.08, 0.08)))
        self.origin = np.array([vx[0], vy[0], vz[0]])
        P = np.stack(np.meshgrid(vx, vy, vz, indexing='ij'), -1).reshape(-1, 3)
        bb = self._base(P)
        vol = bb.copy()
        near = np.abs(bb) < 0.12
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
            live[j[struck | (p[:, 2] < -T - 0.06)]] = False
            t[j] += np.where(struck, 0, np.maximum(d * 0.65, 0.0015))
        j = np.nonzero(hit)[0]
        p = P0[j] + ray[j] * t[j, None]
        for _ in range(4):
            p = p + ray[j] * np.clip(self.stone(p) * 0.7, -0.01, 0.01)[:, None]
        e = 0.0022
        corners = np.array([[1, -1, -1], [-1, -1, 1], [-1, 1, -1], [1, 1, 1.0]])
        N = sum(q * self.stone(p + q * e)[:, None] for q in corners)
        N = _unit(N)
        return j, p, ray[j], N, th, tw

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
        tone = np.clip(0.5 + 0.17 * _noise3(p, 9, self.g3[0]) + 0.10 * _noise3(p, 28, self.g3[1]) + 0.06 * (_noise3(p, 60, self.g3[0]) - 0.5), 0, 1)
        tone *= 1 - 0.30 * _ss(0.9, 2.0, _noise3(p, 150, self.g3[1]))
        depth = np.clip((p[:, 2] + DEPTH_MAX) / DEPTH_MAX, 0, 1)

        occ, tone, depth = stack(occ), stack(tone), stack(depth)

        def fill(a, hit):
            """Smoothly extend the colour under the silhouette so sampling up close does not go dark."""
            w = nd.gaussian_filter(hit.astype(np.float32), 1.4)
            return nd.gaussian_filter(a * hit, 1.4) / np.maximum(w, 1e-4)

        hit = np.zeros(n, np.float32)
        hit[j] = 1.0
        hit = hit.reshape(th, tw)
        cov = hit.copy()
        nx, ny, nz, occ, tone, depth = (fill(a, hit) for a in (nx, ny, nz, occ, tone, depth))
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
        # a shape mask like `bake.py`'s (green < 127 inside) so `bakery.across` finds the digit span
        inside = np.clip(1 - cov * 3, 0, 1)
        mask = np.stack([inside, inside, inside], -1)
        mask = np.ascontiguousarray((np.clip(mask, 0, 1) * 255 + 0.5).astype(np.uint8))
        shape = QImage(mask.data, mask.shape[1], mask.shape[0], mask.shape[1] * 3, QImage.Format.Format_RGB888).copy()
        lap('pictures')
        return {'rock': rock, 'shape': shape}


def rockpictures(text: str, celsius: float = 17.0, axes=None, path=None, seed=SEED, times: dict = None) -> dict:
    """Every picture the dry stone look reads for one number: the carved block and its ink mask."""
    times = {} if times is None else times
    start = time.perf_counter()
    carved = Carved(text, axes=axes, path=path, seed=seed)
    out = carved.pictures(times)
    times['carve'] = round((time.perf_counter() - start) * 1000)
    return out


if __name__ == '__main__':
    import sys
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    text = sys.argv[1] if len(sys.argv) > 1 else '62°'
    out = sys.argv[2] if len(sys.argv) > 2 else '.'
    times = {}
    for name, picture in rockpictures(text, times=times).items():
        picture.save(f'{out}/{name}.png')
    print(text, sum(times.values()), 'ms', times)
