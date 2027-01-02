"""Draws one lava or ice number into a picture with wgpu, on whatever thread owns the `Renderer`.

The looks are `devtools/lava_quick/shaders/lava.frag` and `ice.frag`, the very files the Quick board runs: here their source is
adapted to wgpu (`adapt`) and drawn into a texture that is read back. The settings come from the defaults written in `Lava.qml`
and `Ice.qml` (`defaults`), so there is one place to change a look.

The shaders draw over a picture of what is behind. The picture that comes back holds only what they changed: for every pixel the
least alpha that gives the shader's colour over that ground, so it can lie on the live board without a visible edge.
"""
from __future__ import annotations

import math
import re
import struct
from pathlib import Path
from typing import Optional

import numpy as np

__all__ = ['LAVA_QUICK', 'Renderer', 'adapt', 'available', 'defaults', 'drip', 'lively', 'pack', 'uniforms']

LAVA_QUICK = Path(__file__).resolve().parents[4] / 'devtools' / 'lava_quick'
FIELD_W, FIELD_H = 2.5, 1.7     # the baked field, in its own units (`bake.py`)
PERIOD = 3600.0                  # every pattern in the lava repeats after an hour (`Lava.qml`)

#: Per look: sampler in the shader -> (picture, whether it belongs to the number and not to the look).
PICTURES = {
	'lava': {'shape': ('shape.png', True), 'light': ('light.png', True), 'streams': ('rays.png', True), 'ripples': ('noise.png', False),
	         'boil': ('boil.png', False), 'nextShape': ('shape.png', True), 'nextLight': ('light.png', True)},
	'ice': {'shape': ('shape.png', True), 'light': ('light.png', True), 'strands': ('veins.png', True), 'curve': ('lens.png', True),
	        'broken': ('breaks.png', True), 'rime': ('frost.png', False), 'lines': ('lines.png', False),
	        'held': ('frost.png', False), 'grown': ('frost.png', False)},     # stone in the ice, which only the Quick board has: never read here
	'rock': {'rock': ('rock.png', True), 'seams': ('seams.png', True)},     # warm and plain stone only; stone inside ice is the Quick board's
}

VERTEX = """#version 450
layout(location = 0) out vec2 qt_TexCoord0;
void main() {
	vec2 p = vec2(float((gl_VertexIndex << 1) & 2), float(gl_VertexIndex & 2));
	qt_TexCoord0 = p;
	gl_Position = vec4(p.x * 2.0 - 1.0, 1.0 - p.y * 2.0, 0.0, 1.0);
}
"""

# What the shader changed about the ground `b` to get `c`: premultiplied, with the least alpha that does it.
OVER = """
vec4 over(vec3 c, vec3 b) {
	c = clamp(c, 0.0, 1.0);
	vec3 less = (b - c) / max(b, vec3(1e-4)), more = (c - b) / max(1.0 - b, vec3(1e-4));
	vec3 need = max(less, more);
	float a = clamp(max(need.r, max(need.g, need.b)), 0.0, 1.0);
	if (a < 0.003) return vec4(0.0);
	return vec4(clamp(c - b * (1.0 - a), vec3(0.0), vec3(a)), a);
}
"""


def available() -> bool:
	try:
		import wgpu  # noqa: F401
		return True
	except Exception:  # noqa: BLE001
		return False


# -- the shader's source and settings --

def adapt(source: str) -> tuple[str, list]:
	"""`source` for wgpu, and its samplers as ``[(name, binding)]``. wgpu keeps textures and samplers apart, and has no mipmaps to choose from here."""
	samplers = [(name, int(at)) for at, name in re.findall(r'layout\(binding = (\d+)\) uniform sampler2D (\w+);', source)]
	source = source.replace('#version 440', '#version 450')
	source = re.sub(r'layout\(std140, binding = 0\)', 'layout(std140, set = 0, binding = 0)', source)
	source = re.sub(r'layout\(binding = (\d+)\) uniform sampler2D (\w+);', r'layout(set = 0, binding = \1) uniform texture2D \2;', source)
	source = re.sub(r'\bsampler2D (\w+)', r'texture2D \1', source)
	source = _lookups(source)
	source = source.replace(' * qt_Opacity * here;', ' * qt_Opacity;')      # `here` is always 1 without stone
	source = re.sub(r'fragColor = vec4\((.+), 1\.0\) \* qt_Opacity;', r'fragColor = over(\1, textureLod(sampler2D(ground, smooth_), qt_TexCoord0, 0.0).rgb);', source)
	# The stone block ends in a choice: only itself, or itself over what is behind it.
	source = re.sub(r'fragColor = \(alone > 0\.5 \? (vec4\(.+?\)) : vec4\((.+), 1\.0\)\) \* qt_Opacity;', r'fragColor = alone > 0.5 ? \1 : over(\2, textureLod(sampler2D(ground, smooth_), qt_TexCoord0, 0.0).rgb);', source)
	assert 'qt_Opacity' not in source.split('void main()')[1], 'the shader writes its colour in a way `adapt` does not know'
	head = 'layout(set = 0, binding = 15) uniform sampler smooth_;\n' + OVER
	at = source.index('const vec2 FIELD')
	return source[:at] + head + source[at:], samplers


def _lookups(source: str) -> str:
	"""``texture(name, where)`` as a read of the sharpest level through the one sampler."""
	out, at = [], 0
	for found in re.finditer(r'\btexture\((\w+), ', source):
		depth, end = 1, found.end()
		while depth:
			depth += {'(': 1, ')': -1}.get(source[end], 0)
			end += 1
		if found.start() < at:
			raise ValueError('nested texture reads')
		out += [source[at:found.start()], f'textureLod(sampler2D({found[1]}, smooth_), ', source[found.end():end - 1], ', 0.0)']
		at = end
	return ''.join(out) + source[at:]


def fields(source: str) -> list:
	"""The uniform block's members as ``(name, components, offset)``, laid out as std140 does."""
	block = re.sub(r'//.*', '', source[source.index('uniform buf {') + 13:source.index('};')])
	made, at = [], 0
	for kind, name in re.findall(r'(\w+) (\w+);', block):
		count, align = {'float': (1, 4), 'vec2': (2, 8), 'vec4': (4, 16), 'mat4': (16, 16)}[kind]
		at = (at + align - 1) // align * align
		made.append((name, count, at))
		at += count * 4
	return made


def pack(layout: list, values: dict) -> bytes:
	name, count, at = layout[-1]
	data = bytearray((at + count * 4 + 15) // 16 * 16)
	for name, count, at in layout:
		value = values.get(name, 0.0)
		struct.pack_into(f'{count}f', data, at, *(value if count > 1 and isinstance(value, (tuple, list)) else [float(value)] * count))
	return bytes(data)


def defaults(qml: str) -> dict:
	"""The settings a QML file gives as plain numbers, vectors and colours."""
	number, made = r'-?[\d.]+', {}
	for name, value in re.findall(rf'^\tproperty real (\w+): ({number})\s*(?://.*)?$', qml, re.M):
		made[name] = float(value)
	for name, value in re.findall(r'^\tproperty vector\dd (\w+): Qt\.vector\dd\(([-\d., ]+)\)', qml, re.M):
		made[name] = tuple(float(v) for v in value.split(','))
	for name, value in re.findall(r'^\tproperty color (\w+): "#(\w{6})"', qml, re.M):
		made[name] = tuple(int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))
	return made


# -- the drips, as `Lava.qml` moves them --

def _ease(a, b, x):
	t = min(1.0, max(0.0, (x - a) / (b - a)))
	return t * t * (3 - 2 * t)


def _phase(clock: float, offset: float, look: dict) -> float:
	period = look['period']
	whole = period + look['rest']
	t = ((clock + look['lag']) / whole + offset) % 1 * whole
	return t / period if t < period else 0.0


def lively(clock: float, look: dict) -> bool:
	"""A drop is about to fall, falls, or the rest of it springs back: worth more pictures than the slow boil."""
	return any(_phase(clock, offset, look) > 0.5 for offset in (0.0, 0.46))


def drip(p: float, far: float, big: float) -> dict:
	"""A bead gathers, runs down ever faster, the neck gives way, the drop falls and what is left is pulled back up."""
	if p < 0.64:
		s, rb = max(0.0, (p - 0.10) / 0.54), big * (0.55 + 0.45 * _ease(0, 0.42, p))
		return {'L': -0.045 + 0.075 * _ease(0, 0.30, p) + (far - 0.03) * s ** 2.4, 'rb': rb, 'neck': rb * (0.80 - 0.52 * _ease(0.15, 0.60, p)),
		        'pinch': _ease(0.54, 0.64, p), 'fall': 0.0, 'stretch': 0.0}
	u = (p - 0.64) / 0.36
	back = math.exp(-u * 7.5)
	return {'L': -0.045 + (far * 0.60 + 0.045) * back * (1 + 0.10 * math.sin(u * 20) * math.exp(-u * 5)), 'rb': big * (0.55 - 0.12 * back),
	        'neck': big * (0.25 + 0.35 * (1 - back)), 'pinch': 0.0, 'fall': far + 0.10 * u + 1.55 * u * u, 'stretch': 1 + 0.55 * math.exp(-u * 9)}


def uniforms(look: str, settings: dict, clock: float = 0.0, hang=(), props: Optional[dict] = None, inner: float = 0.0) -> dict:
	"""What the shader wants to know for one picture."""
	values = {**settings, **(props or {})}
	if look == 'rock':
		dark, light = settings['darkColour'], settings['lightColour']
		return {**values, 'time': clock % PERIOD, 'alone': 0.0, 'darkStone': (*dark, 1.0), 'lightStone': (*light, 1.0)}
	values['edgeLight'] = (*values['edgeColour'], values['edge'])
	if look == 'ice':
		return {**values, 'inner': inner}
	hang = [v for at in ([*hang] + [[-9, 0], [-9, 0]])[:2] for v in at]
	floor = values['floor']
	one = drip(_phase(clock, 0.0, values), min(0.27, floor - hang[1] - 0.15), 0.0432)
	two = drip(_phase(clock, 0.46, values), min(0.31, floor - hang[3] - 0.15), 0.0444)
	beads = [size * (1 - _ease(floor - 0.14, floor - 0.02, y + drop['fall'])) for size, y, drop in ((0.0441, hang[1], one), (0.0453, hang[3], two))]
	return {**values, 'time': clock % PERIOD, 'rise': clock / 8 % 1, 'melt': 0.0, 'roots': hang, 'beads': beads,
	        'dripA': (one['L'], one['rb'], one['neck'], one['pinch']), 'dripB': (two['L'], two['rb'], two['neck'], two['pinch']),
	        'drops': (one['fall'], one['stretch'] if beads[0] > 0.002 else 0.0, two['fall'], two['stretch'] if beads[1] > 0.002 else 0.0)}


# -- drawing --

class Renderer:
	"""One wgpu device with the two looks on it. Made, used and dropped on one thread."""

	def __init__(self):
		import os
		import wgpu
		self.wgpu = wgpu
		power = os.environ.get('LEVITY_GOO_GPU_POWER') or 'high-performance'
		adapter = wgpu.gpu.request_adapter_sync(power_preference={'low': 'low-power'}.get(power, power))
		if adapter is None:
			raise RuntimeError('no wgpu adapter')
		self.device = adapter.request_device_sync()
		self.description = f"{adapter.info.get('backend_type', '?')} {adapter.info.get('device', '?')}"
		self.sampler = self.device.create_sampler(mag_filter='linear', min_filter='linear')
		self.looks: dict = {}       # look -> (pipeline, samplers, uniform layout, settings)
		self.fixed: dict = {}       # picture of a look -> its texture
		self.numbers: dict = {}     # slot -> (folder, {picture: texture})
		self.grounds: dict = {}     # slot -> (version, texture)
		self.targets: dict = {}     # slot -> (w, h, texture, buffer, bytes per row)

	def look(self, name: str):
		if name not in self.looks:
			source = (LAVA_QUICK / 'shaders' / f'{name}.frag').read_text(encoding='utf-8')
			settings = defaults((LAVA_QUICK / f'{name.capitalize()}.qml').read_text(encoding='utf-8'))
			code, samplers = adapt(source)
			vertex = self.device.create_shader_module(label='vert', code=VERTEX)
			fragment = self.device.create_shader_module(label='frag', code=code)
			pipeline = self.device.create_render_pipeline(
				layout='auto', vertex={'module': vertex, 'entry_point': 'main'},
				fragment={'module': fragment, 'entry_point': 'main', 'targets': [{'format': 'rgba8unorm'}]}, primitive={'topology': 'triangle-list'})
			self.looks[name] = pipeline, samplers, fields(source), settings
		return self.looks[name]

	def _upload(self, pixels: np.ndarray):
		usage = self.wgpu.TextureUsage
		h, w = pixels.shape[:2]
		texture = self.device.create_texture(size=(w, h, 1), format='rgba8unorm', usage=usage.TEXTURE_BINDING | usage.COPY_DST)
		self.device.queue.write_texture({'texture': texture}, np.ascontiguousarray(pixels), {'bytes_per_row': w * 4, 'rows_per_image': h}, (w, h, 1))
		return texture

	def _load(self, path: Path):
		from PySide6.QtGui import QImage
		image = QImage(str(path))
		if image.isNull():
			raise OSError(f'could not read {path}')
		image = image.convertToFormat(QImage.Format.Format_RGBA8888)
		return self._upload(np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width() * 4].reshape(image.height(), image.width(), 4))

	def _pictures(self, slot: str, look: str, folder: str) -> dict:
		if self.numbers.get(slot, (None,))[0] != folder:
			self.numbers[slot] = folder, {name: self._load(Path(folder) / name) for name in {file for file, own in PICTURES[look].values() if own}}
		return self.numbers[slot][1]

	def forget(self, slot: str) -> None:
		for kept in (self.numbers, self.grounds, self.targets):
			kept.pop(slot, None)

	def _target(self, slot: str, w: int, h: int):
		made = self.targets.get(slot)
		if made is None or made[:2] != (w, h):
			wgpu, row = self.wgpu, (w * 4 + 255) // 256 * 256
			texture = self.device.create_texture(size=(w, h, 1), format='rgba8unorm', usage=wgpu.TextureUsage.RENDER_ATTACHMENT | wgpu.TextureUsage.COPY_SRC)
			buffer = self.device.create_buffer(size=row * h, usage=wgpu.BufferUsage.COPY_DST | wgpu.BufferUsage.MAP_READ)
			made = self.targets[slot] = w, h, texture, buffer, row
		return made

	def draw(self, slot: str, look: str, folder: str, ground: np.ndarray, version, clock: float = 0.0, hang=(), props=None, inner: float = 0.0) -> np.ndarray:
		"""The number as H x W x 4 premultiplied bytes, as big as `ground` (H x W x 4 bytes, what is behind it; `version` says when it is another one)."""
		wgpu, device = self.wgpu, self.device
		pipeline, samplers, layout, settings = self.look(look)
		if self.grounds.get(slot, (None,))[0] != version:
			self.grounds[slot] = version, self._upload(ground)
		own = self._pictures(slot, look, folder)
		data = pack(layout, uniforms(look, settings, clock, hang, props, inner))
		block = device.create_buffer_with_data(data=data, usage=wgpu.BufferUsage.UNIFORM)
		entries = [{'binding': 0, 'resource': {'buffer': block, 'offset': 0, 'size': len(data)}}, {'binding': 15, 'resource': self.sampler}]
		for name, at in samplers:
			if name == 'ground':
				texture = self.grounds[slot][1]
			else:
				file, mine = PICTURES[look][name]
				if not mine and (look, file) not in self.fixed:
					self.fixed[look, file] = self._load(LAVA_QUICK / 'baked' / file)
				texture = own[file] if mine else self.fixed[look, file]
			entries.append({'binding': at, 'resource': texture.create_view()})
		w, h, target, buffer, row = self._target(slot, ground.shape[1], ground.shape[0])
		encoder = device.create_command_encoder()
		pass_ = encoder.begin_render_pass(color_attachments=[{'view': target.create_view(), 'load_op': 'clear', 'store_op': 'store', 'clear_value': (0, 0, 0, 0)}])
		pass_.set_pipeline(pipeline)
		pass_.set_bind_group(0, device.create_bind_group(layout=pipeline.get_bind_group_layout(0), entries=entries))
		pass_.draw(3)
		pass_.end()
		encoder.copy_texture_to_buffer({'texture': target}, {'buffer': buffer, 'offset': 0, 'bytes_per_row': row, 'rows_per_image': h}, (w, h, 1))
		device.queue.submit([encoder.finish()])
		buffer.map_sync(wgpu.MapMode.READ)
		raw = np.frombuffer(buffer.read_mapped(copy=True), np.uint8)
		buffer.unmap()
		return raw.reshape(h, row)[:, :w * 4].reshape(h, w, 4)


