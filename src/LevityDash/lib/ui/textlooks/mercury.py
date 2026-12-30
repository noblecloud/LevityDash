"""Numbers poured in mercury, for a pressure reading: the metal a barometer weighs the air with (inHg is inches of it).

Mercury does not wet what it lies on, so it stands up in fat round beads with steep sides and pulls its corners in. It is a mirror, so all
there is to draw is the room: for every point the direction the surface sends the eye is worked out from its slope, and looked up in a small
made-up room with a bright ceiling, a dark band at the horizon and a floor in the label's own colour. The bands bend round every curve of a
figure, which is what makes the eye read it as liquid metal. A few loose beads lie about, as they do when it is spilled.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as nd

from . import over, smoothstep
from .water import _linear, _place_drops, _signed, _srgb, _swell

REACH = (0.17, 0.14, 0.17, 0.22)

SETTINGS = {
	'beads': (0.2, 0.0, 1.0, 'how many loose beads lie around the letters'),
	'contrast': (0.75, 0.0, 1.0, 'how dark the dark parts of the reflection are'),
	'tint': (0.5, 0.0, 1.0, "how much of the label's colour shows in the metal"),
	'ripple': (0.4, 0.0, 1.0, 'how uneven the surface is'),
}


def _room(up, side, facing, ink, light, contrast, tint):
	"""Linear RGB of the room in a direction: `up` -1 (floor) to 1 (ceiling), `side` -1 to 1 towards the light, `facing` 1 back at the eye."""
	key, sky = np.asarray(light.key, np.float32), np.asarray(light.ambient, np.float32)
	steel = np.float32((0.86, 0.90, 0.97))
	ceiling = steel * (0.55 + 0.25 * key + 0.20 * sky)
	dark = np.float32((0.020, 0.022, 0.030)) * (1 + 5 * (1 - contrast)) + ink * 0.05 * tint
	middle = steel * 0.42 * (1 - 0.45 * tint) + ink * 0.30 * tint
	floor = steel * 0.30 * (1 - tint) + ink * 0.62 * tint

	def mix(a, b, t):
		return a + (b - a) * t[..., None]
	colour = mix(np.broadcast_to(middle, up.shape + (3,)), np.broadcast_to(ceiling, up.shape + (3,)), smoothstep(0.10, 0.50, up))
	# the far wall under the ceiling light: the dark band that makes metal look like metal
	colour = mix(colour, np.broadcast_to(dark, up.shape + (3,)), smoothstep(0.02, -0.10, up) * (0.55 + 0.45 * contrast))
	colour = mix(colour, np.broadcast_to(floor, up.shape + (3,)), smoothstep(-0.34, -0.72, up))
	# above the ceiling light the room goes dim again, so the top edge of a figure has a line of its own
	colour = mix(colour, np.broadcast_to(dark * 2 + steel * 0.10, up.shape + (3,)), smoothstep(0.86, 0.97, up) * 0.75)
	# a window on the side the light comes from
	window = smoothstep(0.30, 0.42, side) * smoothstep(0.78, 0.66, side) * smoothstep(0.16, 0.26, up) * smoothstep(0.80, 0.70, up)
	return colour + window[..., None] * (0.5 + 0.5 * key) * 0.9


def render(canvas, beads=0.2, contrast=0.75, tint=0.5, ripple=0.4):
	k = max(1, int(np.ceil(150 / canvas.px)))   # small labels are worked out larger, or the bands break into steps
	px = float(canvas.px) * k
	mask = nd.zoom(canvas.mask, k, order=1, grid_mode=True, mode='nearest') if k > 1 else canvas.mask
	height, width = mask.shape
	big = type(canvas)(mask, px, canvas.ink, canvas.light, canvas.seed)
	light = canvas.light
	half = max(big.stroke * px, 1.0)

	# the outline with its corners pulled in
	soft = max(min(0.30 * big.stroke, 0.022) * px, 0.5)
	sdf = _signed(np.clip((nd.gaussian_filter(mask, soft) - 0.47) * max(soft * 2.2, 1) + 0.5, 0, 1))
	sdf = nd.gaussian_filter(sdf, max(0.005 * px, 0.5))
	solid = sdf.copy()

	# the swell of the metal, solved small
	scale = min(1.0, 150.0 / px)
	small = nd.zoom(sdf, scale, order=1) if scale < 1 else sdf
	u = _swell(small > 0) / (scale * scale)
	if scale < 1:
		u = nd.map_coordinates(u, np.broadcast_arrays(np.linspace(0, u.shape[0] - 1, height)[:, None], np.linspace(0, u.shape[1] - 1, width)[None]), order=1)
	bead = np.sqrt(np.maximum(np.minimum(u, np.maximum(sdf, 0) * 2.2 * half), 0))
	bead = nd.gaussian_filter(bead, max(0.010 * px, 0.7))
	bead = bead * (1 + 0.10 * ripple * big.noise(0.34, 5)) + ripple * 0.0035 * px * big.noise(0.16, 6) * np.clip(sdf / half, 0, 1)
	gy, gx = np.gradient(bead)
	steep = 1.05
	nx, ny = -gx * steep, -gy * steep

	# loose beads: round caps with the same metal
	for cx, cy, rx, ry, _ in _place_drops(big, sdf, beads):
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
	nz = 1 / np.sqrt(1 + nx * nx + ny * ny)
	nx, ny = nx * nz, ny * nz
	# the eye looks straight in; what it sees is the room in the mirrored direction, the room tipped a little so flat metal is bright
	rx_, ry_, rz = 2 * nz * nx, 2 * nz * ny, 2 * nz * nz - 1
	tip = 0.36
	up = -ry_ * np.cos(tip) + rz * np.sin(tip)
	side = rx_ * np.sign(light.toward[0] or -1.0)
	ink = _linear(canvas.ink)
	colour = _room(up, side, rz, ink, light, contrast, tint)

	# close to the rim the metal sees the card it lies on
	rim = np.exp(-np.maximum(solid, 0) / max(0.012 * px, 0.8))
	colour = colour * (1 - 0.45 * rim[..., None]) + ink * (0.30 * tint * rim)[..., None]
	# the lamp itself, small and hot
	lx, ly, lz = np.asarray(light.toward) / np.linalg.norm(light.toward)
	hot = np.clip(rx_ * lx + ry_ * ly + rz * lz, 0, 1)
	colour = colour + (hot ** 90 * 1.6 + hot ** 14 * 0.10)[..., None] * (0.6 + 0.4 * np.asarray(light.key, np.float32))
	colour = colour * (0.90 + 0.10 * light.level)

	out = np.concatenate([_srgb(colour).astype(np.float32) * cover[..., None], cover[..., None]], -1)

	# contact shadow, tight, then a soft one away from the light
	flat = max(float(np.hypot(lx, ly)), 1e-3)
	drop = 0.030 * px
	near = nd.gaussian_filter(cover, 0.010 * px)
	far = nd.gaussian_filter(nd.shift(cover, (-ly / flat * drop, -lx / flat * drop), order=1), 0.030 * px)
	shade = np.clip(0.45 * near + 0.45 * far, 0, 1) * (1 - cover)
	out = over(out, np.concatenate([np.zeros(cover.shape + (3,)), shade[..., None]], -1))

	ramp = max(0.02 * px, 2.0)
	fade = np.minimum(np.arange(height), np.arange(height)[::-1])[:, None], np.minimum(np.arange(width), np.arange(width)[::-1])[None]
	out = out * (np.clip(fade[0] / ramp, 0, 1) * np.clip(fade[1] / ramp, 0, 1))[..., None]
	if k > 1:
		out = out.reshape(height // k, k, width // k, k, 4).mean((1, 3))
	return out.astype(np.float32)


def render_gpu(canvas, beads=0.2, contrast=0.75, tint=0.5, ripple=0.4) -> np.ndarray:
	"""The same picture drawn in WGSL on the GPU (`mercurygpu.py`, `gpu.py`); `render` above stays the reference."""
	from . import mercurygpu
	return mercurygpu.render_gpu(canvas, beads=beads, contrast=contrast, tint=tint, ripple=ripple)
