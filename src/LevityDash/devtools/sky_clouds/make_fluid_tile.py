#!/usr/bin/env python3
"""Bakes the fluid tile `canvas/shaders/fluid_tile.png` that `[Sky] cloud-fluid` reads (side view, `Q_HEAP`).

    python make_fluid_tile.py [--out PATH] [--seed N] [--steps N] ...      (numpy and the standard library only)

What it is: a seamlessly periodic 3D field, 64 x 64 x 64, from a small incompressible Navier-Stokes run. A band-limited
random divergence-free velocity field is stepped in 3D by a pseudo-spectral solver (FFT, 2/3 dealiasing, viscosity,
midpoint RK2; periodic by construction), and a tileable multi-octave scalar rides along (semi-Lagrangian advection with
periodic wrap and a little diffusion). The turbulence folds and tears the scalar into sheets and filaments, which plain
Worley or value noise does not. Nothing is copied: the code, the random numbers and the picture are our own work.
The idea (cloud edges and cirrus look torn and wispy when their density is shaped by a periodic 3D texture out of a small fluid
simulation) comes from looking at https://github.com/Michalogene/cloud-atlas; no code or texture of it was read or used here.

Licence of the output: our own work, CC0 (public domain dedication); the script is GPL-3.0-or-later like the rest of the repo.

Packing, 512 x 512 RGBA8: the 64 slices (z = 0..63) in 8 x 8 cells of 64 x 64 texels, slice z at column z % 8, row z // 8, and in a slice
x runs right, y runs down (texel (x, y) of slice z is field[z, y, x]).
    R  the scalar after advection, rank-equalised to 0..1 (uniform: a threshold of t keeps the share 1 - t of space)
    G  velocity x \\
    B  velocity y  > the final velocity, divided by 2.5 sigma and clipped, 0.5 = 0 (a smooth divergence-free vector: a warp that folds, not shears)
    A  velocity z /
The shader reads it trilinearly with the lattice period of its own choosing (`FLUID_PERIOD` in `clouds.frag`), wrapping on all three axes.

Tunable parameters (the defaults are what is committed; the seed is fixed so the run repeats):
    SEED      7        the random generator
    N         64       cells a side (the shader and the PNG layout assume 64)
    K0        3.5      wavenumber the initial turbulence peaks at (lower = bigger eddies)
    STEPS     90       Navier-Stokes / advection steps (more = more folded; 0 = the plain starting noise)
    DT        0.04     a step in eddy time (also limited by CFL, `CFL`)
    NU        0.004    viscosity (more = smoother, fewer tiny eddies)
    KAPPA     0.0004   scalar diffusion (more = softer filaments)
    BETA      1.6      the scalar's starting spectrum falls as k^-BETA (higher = smoother start, fewer small features)
    VEL_KC    2.5      the stored velocity is low-passed (Gaussian, wavenumber) so it is a smooth warp and the PNG stays small
    VEL_BITS  5        bits kept of the velocity channels (SCALAR_BITS 7 for the scalar); trilinear reading hides the steps
"""
from __future__ import annotations

import argparse
import struct
import sys
import zlib
from pathlib import Path

import numpy as np

SEED = 7
N = 64
K0 = 3.5
STEPS = 90
DT = 0.04
CFL = 0.45
NU = 0.004
KAPPA = 0.0004
BETA = 1.6
VEL_SIGMAS = 2.5
VEL_KC = 2.5
VEL_BITS = 5
SCALAR_BITS = 7

DEFAULT_OUT = Path(__file__).resolve().parents[2] / 'lib' / 'ui' / 'frontends' / 'PySide' / 'canvas' / 'shaders' / 'fluid_tile.png'


def _wavenumbers(n: int):
	"""kx, ky, kz for `rfftn` of an array indexed [z, y, x] (integer wavenumbers), and |k|^2."""
	k = np.fft.fftfreq(n, 1.0 / n)
	kx = np.fft.rfftfreq(n, 1.0 / n)
	kz, ky, kx = np.meshgrid(k, k, kx, indexing='ij')
	k2 = kx * kx + ky * ky + kz * kz
	return kx, ky, kz, k2


def _random_spectrum(rng, n: int, amp):
	"""A real periodic field whose Fourier amplitudes are `amp(|k|)` with random phases (white noise filtered, so it tiles)."""
	white = rng.standard_normal((n, n, n))
	kx, ky, kz, k2 = _wavenumbers(n)
	return np.fft.irfftn(np.fft.rfftn(white) * amp(np.sqrt(k2)), s=(n, n, n), axes=(0, 1, 2))


def initial_velocity(rng, n: int = N, k0: float = K0):
	"""Divergence-free random velocity, rms 1 per component, energy near |k| = k0."""
	kx, ky, kz, k2 = _wavenumbers(n)
	amp = lambda k: (k / k0) ** 2 * np.exp(-((k / k0) ** 2))
	comps = [_random_spectrum(rng, n, amp) for _ in range(3)]
	return project(np.array([np.fft.rfftn(c) for c in comps]), (kx, ky, kz, k2), n)


def project(uh, waves, n: int = N):
	"""Remove the part of the spectrum along k (the pressure), so div u = 0; returns real-space velocity (3, n, n, n)."""
	kx, ky, kz, k2 = waves
	k2s = np.where(k2 == 0, 1.0, k2)
	div = (kx * uh[0] + ky * uh[1] + kz * uh[2]) / k2s
	out = np.array([uh[0] - kx * div, uh[1] - ky * div, uh[2] - kz * div])
	out[:, 0, 0, 0] = 0.0  # no mean flow
	u = np.array([np.fft.irfftn(c, s=(n, n, n), axes=(0, 1, 2)) for c in out])
	return u / (u.std() or 1.0)


def _rhs(uh, waves, mask, nu, n):
	"""d u / dt for the Navier-Stokes equations in rotational form, in Fourier space (pressure by projection, viscosity, 2/3 dealiasing)."""
	kx, ky, kz, k2 = waves
	u = [np.fft.irfftn(c, s=(n, n, n), axes=(0, 1, 2)) for c in uh]
	w = [np.fft.irfftn(1j * (ky * uh[2] - kz * uh[1]), s=(n, n, n), axes=(0, 1, 2)),
	     np.fft.irfftn(1j * (kz * uh[0] - kx * uh[2]), s=(n, n, n), axes=(0, 1, 2)),
	     np.fft.irfftn(1j * (kx * uh[1] - ky * uh[0]), s=(n, n, n), axes=(0, 1, 2))]
	cross = [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]]
	nl = np.array([np.fft.rfftn(c) for c in cross]) * mask
	k2s = np.where(k2 == 0, 1.0, k2)
	div = (kx * nl[0] + ky * nl[1] + kz * nl[2]) / k2s
	nl = np.array([nl[0] - kx * div, nl[1] - ky * div, nl[2] - kz * div])
	return nl - nu * k2 * uh


def advect(s, u, dt: float, dx: float = 1.0):
	"""Semi-Lagrangian step of scalar `s` (n, n, n) by velocity `u` (3, n, n, n; x, y, z; velocity in cells per unit time), trilinear, periodic."""
	n = s.shape[0]
	zz, yy, xx = np.meshgrid(np.arange(n), np.arange(n), np.arange(n), indexing='ij')
	x = (xx - u[0] * dt) % n
	y = (yy - u[1] * dt) % n
	z = (zz - u[2] * dt) % n
	x0, y0, z0 = np.floor(x).astype(int), np.floor(y).astype(int), np.floor(z).astype(int)
	fx, fy, fz = x - x0, y - y0, z - z0
	x1, y1, z1 = (x0 + 1) % n, (y0 + 1) % n, (z0 + 1) % n
	out = np.zeros_like(s)
	for zi, wz in ((z0, 1 - fz), (z1, fz)):
		for yi, wy in ((y0, 1 - fy), (y1, fy)):
			for xi, wx in ((x0, 1 - fx), (x1, fx)):
				out += s[zi, yi, xi] * (wz * wy * wx)
	return out


def simulate(seed: int = SEED, n: int = N, k0: float = K0, steps: int = STEPS, dt: float = DT, cfl: float = CFL,
             nu: float = NU, kappa: float = KAPPA, beta: float = BETA):
	"""Run the fluid. Returns `(scalar, velocity)`: (n, n, n) and (3, n, n, n) (x, y, z), both periodic."""
	rng = np.random.default_rng(seed)
	waves = _wavenumbers(n)
	kx, ky, kz, k2 = waves
	kmax = n / 3.0
	mask = (np.abs(kx) < kmax) & (np.abs(ky) < kmax) & (np.abs(kz) < kmax)
	u = initial_velocity(rng, n, k0)
	scalar = _random_spectrum(rng, n, lambda k: np.where(k < 1, 0.0, np.maximum(k, 1.0) ** (-beta)))
	scalar /= scalar.std()
	uh = np.array([np.fft.rfftn(c) for c in u]) * mask
	diffuse = np.exp(-kappa * k2 * dt)
	for _ in range(steps):
		umax = max(float(np.abs(np.array([np.fft.irfftn(c, s=(n, n, n), axes=(0, 1, 2)) for c in uh])).max()), 1e-6)
		h = min(dt, cfl * (2.0 * np.pi / n) / umax)  # eddy time; the grid spacing is 2 pi / n
		k1 = _rhs(uh, waves, mask, nu, n)
		k2h = _rhs(uh + 0.5 * h * k1, waves, mask, nu, n)
		uh = uh + h * k2h
		u = np.array([np.fft.irfftn(c, s=(n, n, n), axes=(0, 1, 2)) for c in uh])
		cells = u * (n / (2.0 * np.pi))  # velocity in cells per unit time
		scalar = advect(scalar, cells, h)
		scalar = np.fft.irfftn(np.fft.rfftn(scalar) * np.exp(-kappa * k2 * h), s=(n, n, n), axes=(0, 1, 2))
	u = np.array([np.fft.irfftn(c, s=(n, n, n), axes=(0, 1, 2)) for c in uh])
	return scalar, u


def equalise(a):
	"""Ranks of the values, 0..1 (uniform; ties by order, so the result is exactly reproducible)."""
	flat = a.ravel()
	order = np.argsort(flat, kind='stable')
	out = np.empty(flat.size)
	out[order] = (np.arange(flat.size) + 0.5) / flat.size
	return out.reshape(a.shape)


def pack(scalar, u, sigmas: float = VEL_SIGMAS):
	"""The 512 x 512 RGBA8 atlas (see the header) of a scalar (n, n, n) and a velocity (3, n, n, n)."""
	n = scalar.shape[0]
	cols = int(round(np.sqrt(n)))
	assert cols * cols == n, 'the layout wants n = 64 (8 x 8 slices)'
	_, _, _, k2 = _wavenumbers(n)
	keep = np.exp(-k2 / (2.0 * VEL_KC * VEL_KC))
	u = np.array([np.fft.irfftn(np.fft.rfftn(c) * keep, s=(n, n, n), axes=(0, 1, 2)) for c in u])
	sd = u.std() or 1.0
	levels = float(2 ** VEL_BITS - 1)
	vel = [np.round(np.clip(0.5 + 0.5 * c / (sigmas * sd), 0.0, 1.0) * levels) / levels for c in u]
	sl = float(2 ** SCALAR_BITS - 1)
	chans = [np.floor(equalise(scalar) * (sl + 1)) / sl] + vel
	vol = np.round(np.stack(chans, axis=-1) * 255.0).astype(np.uint8)  # [z, y, x, c]
	atlas = np.zeros((cols * n, cols * n, 4), np.uint8)
	for k in range(n):
		r, c = divmod(k, cols)
		atlas[r * n:(r + 1) * n, c * n:(c + 1) * n] = vol[k]
	return atlas


def unpack(atlas):
	"""The volume [z, y, x, c] back out of the atlas (as the shader reads it)."""
	n = 64
	cols = atlas.shape[1] // n
	vol = np.zeros((n, n, n, 4), np.uint8)
	for k in range(n):
		r, c = divmod(k, cols)
		vol[k] = atlas[r * n:(r + 1) * n, c * n:(c + 1) * n]
	return vol


def write_png(path, rgba) -> int:
	"""8-bit RGBA PNG with the standard library only (filter 1, Sub, on every row, deflate 9). Returns the size in bytes."""
	h, w, _ = rgba.shape
	sub = np.concatenate([rgba[:, :1], rgba[:, 1:] - rgba[:, :-1]], axis=1).astype(np.uint8)  # uint8 arithmetic wraps, as the filter wants
	raw = b''.join(b'\x01' + sub[y].tobytes() for y in range(h))

	def chunk(tag, data):
		body = tag + data
		return struct.pack('>I', len(data)) + body + struct.pack('>I', zlib.crc32(body) & 0xffffffff)

	blob = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b'')
	Path(path).write_bytes(blob)
	return len(blob)


def read_png(path):
	"""Reads a PNG written by `write_png` (8-bit RGBA, Sub-filtered rows) back to an array, for the tests."""
	data = Path(path).read_bytes()
	assert data[:8] == b'\x89PNG\r\n\x1a\n'
	pos, idat, w, h = 8, b'', 0, 0
	while pos < len(data):
		(length,) = struct.unpack('>I', data[pos:pos + 4])
		tag, body = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + length]
		if tag == b'IHDR':
			w, h, depth, ctype = struct.unpack('>IIBB', body[:10])
			assert (depth, ctype) == (8, 6)
		elif tag == b'IDAT':
			idat += body
		pos += 12 + length
	raw = zlib.decompress(idat)
	stride = w * 4 + 1
	rows = []
	for y in range(h):
		assert raw[y * stride] == 1, 'only filter 1 (Sub) is read'
		row = np.frombuffer(raw[y * stride + 1:(y + 1) * stride], np.uint8).reshape(w, 4)
		rows.append(np.cumsum(row.astype(np.uint32), axis=0).astype(np.uint8))
	return np.stack(rows)


def main(argv=None) -> int:
	p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	p.add_argument('--out', default=str(DEFAULT_OUT))
	p.add_argument('--seed', type=int, default=SEED)
	p.add_argument('--steps', type=int, default=STEPS)
	p.add_argument('--k0', type=float, default=K0)
	p.add_argument('--nu', type=float, default=NU)
	p.add_argument('--kappa', type=float, default=KAPPA)
	p.add_argument('--beta', type=float, default=BETA)
	a = p.parse_args(argv)
	scalar, u = simulate(seed=a.seed, steps=a.steps, k0=a.k0, nu=a.nu, kappa=a.kappa, beta=a.beta)
	size = write_png(a.out, pack(scalar, u))
	print(f'{a.out}: 512x512 RGBA8, {size} bytes')
	return 0


if __name__ == '__main__':
	sys.exit(main())
