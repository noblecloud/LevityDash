"""Materials for segment retro displays: led, vfd, numitron, plasma, lcd, bubble-led.

A material is a look, not a kind: given one glyph's lit mask and unlit mask it returns the lit and
ghost pictures (premultiplied RGBA) and the glass (`paper`) underneath. The 16-segment shapes of
task 68 are the expected input; until that kind lands, the `blocks` reference kind accepts
`look: {material: ...}` as a working demonstration (`Displays/retro/materials.py` is the Qt
adapter that turns these numpy pictures into QImages).

Names: the six materials are `led` (aliases `led-red`, `led-green`, `led-amber`), `vfd`,
`numitron`, `plasma`, `lcd` and `bubble-led`. Each module declares `REACH` (how far its glow reaches
past the cell, shares of the cell height, as a text look does) and `SETTINGS` (name:
(default, lowest, highest, description), as a text look does). `normalize(name, look, upClose=False,
colour_resolver=...)` validates the look, resolves theme tokens and turns off the details that alias
at the across-the-room size.
"""
from __future__ import annotations

from typing import Any, Optional

import numpy as np

from . import bubble_led, common, lcd, led, numitron, plasma, vfd
from .common import MaterialError

__all__ = [
	'MaterialError', 'MATERIALS', 'ALIASES', 'NAMES', 'names', 'materialFor', 'reach', 'settingsSpec',
	'normalize', 'render', 'paper', 'transition', 'roomLook', 'padding',
]

#: The six materials of task 69, by the name a `look: {material: ...}` writes.
MATERIALS = {
	'led': led,
	'vfd': vfd,
	'numitron': numitron,
	'plasma': plasma,
	'lcd': lcd,
	'bubble-led': bubble_led,
}

#: Names that are one material with a default colour changed.
ALIASES = {
	'led-red': ('led', {'colour': '#ff3b1f'}),
	'led-green': ('led', {'colour': '#33ff66'}),
	'led-amber': ('led', {'colour': '#ffb000'}),
}

#: Every name a dashboard may write, in docs order.
NAMES = ('led', 'led-red', 'led-green', 'led-amber', 'vfd', 'numitron', 'plasma', 'lcd', 'bubble-led')


def names() -> tuple:
	return NAMES


def materialFor(name: Any) -> tuple:
	"""`(canonical name, module, forced settings)`; an unknown name names the known ones."""
	key = str(name if name is not None else '').strip().lower()
	if key in ALIASES:
		base, forced = ALIASES[key]
		return base, MATERIALS[base], dict(forced)
	module = MATERIALS.get(key)
	if module is None:
		raise MaterialError(f'unknown material {name!r}; known materials: {", ".join(NAMES)}')
	return key, module, {}


def reach(name: Any) -> tuple:
	return tuple(materialFor(name)[1].REACH)


def padding(name: Any, px: float) -> tuple:
	"""`(left, top, right, bottom)` pixels of padding round a cell `px` pixels tall."""
	return common.padding(reach(name), px)


def settingsSpec(name: Any) -> dict:
	return dict(materialFor(name)[1].SETTINGS)


def roomLook(name: Any, settings: dict) -> dict:
	"""Lower the glow and turn off the details that alias across the room, as task 69 asks."""
	out = dict(settings)
	if 'glow' in out:
		out['glow'] = max(0.0, min(1.0, float(out['glow']) * 0.55))
	for key in ('mesh',):
		if key in out:
			out[key] = 0.0
	for key in ('filament', 'wires'):
		if key in out:
			out[key] = False
	if 'reflection' in out:
		out['reflection'] = 0.0
	# LCD keeps its ghost and ground; only the fine glass detail goes.
	return out


def normalize(name: Any, raw: Optional[dict] = None, upClose: bool = True,
              colourResolver=None) -> tuple:
	"""Validate a `material` look; returns `(canonical name, settings)`.

	Colours may be hex strings or theme tokens; `colourResolver` turns a token into a hex string.
	Unknown keys and values raise `MaterialError` naming what is allowed. At `upClose=False` the
	mesh, filament, wires and reflection are off and the glow is lowered (`roomLook`).
	"""
	canonical, module, forced = materialFor(name)
	raw = dict(raw) if raw else {}
	raw.pop('material', None)
	raw.pop('shape', None)
	if 'color' in raw and 'colour' not in raw:
		raw['colour'] = raw.pop('color')
	raw.pop('color', None)
	unknown = set(raw) - set(module.SETTINGS)
	if unknown:
		raise MaterialError(
			f'{canonical} material has no setting {", ".join(sorted(map(str, unknown)))}; '
			f'it has: {", ".join(sorted(module.SETTINGS))}')
	out = {key: spec[0] for key, spec in module.SETTINGS.items()}
	out.update(forced)
	for key, value in raw.items():
		out[key] = common.validate(canonical, key, value, module.SETTINGS[key], colourResolver)
	if not upClose:
		out = roomLook(canonical, out)
	return canonical, out


def _reapply(name: Any, settings: Optional[dict], force: Optional[dict] = None) -> tuple:
	canonical, module, forced = materialFor(name)
	out = {key: spec[0] for key, spec in module.SETTINGS.items()}
	out.update(forced)
	if settings:
		# Only known settings; a direct caller (devtools/tests) may pass a partial dict.
		for key, value in settings.items():
			if key in out:
				out[key] = value
	if force:
		out.update(force)
	return canonical, module, out


def paper(name: Any, width: int, height: int, settings: Optional[dict] = None) -> np.ndarray:
	"""The glass/ground picture for a cell `width` x `height` pixels, padded by `REACH`."""
	_, module, chosen = _reapply(name, settings)
	return module.paper(int(width), int(height), **chosen)


def render(name: Any, lit, unlit, px: float, settings: Optional[dict] = None, **force) -> tuple:
	"""`(lit_picture, ghost_picture)` premultiplied RGBA for one glyph's masks."""
	_, module, chosen = _reapply(name, settings, force or None)
	return module.render(lit, unlit, float(px), **chosen)


def transition(name: Any, old_lit, new_lit, unlit, px: float, t: float,
               settings: Optional[dict] = None) -> tuple:
	"""One frame of a change (`t` 0..1). Only numitron has a fade; others change instantly."""
	canonical, module, chosen = _reapply(name, settings)
	if canonical == 'numitron':
		return module.transition(old_lit, new_lit, unlit, float(px), float(t), **chosen)
	return module.render(new_lit, unlit, float(px), **chosen)
